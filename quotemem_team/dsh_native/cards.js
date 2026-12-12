import { createHash, randomUUID } from 'node:crypto';
import { mkdir, writeFile } from 'node:fs/promises';
import { homedir } from 'node:os';
import { join, resolve } from 'node:path';
import { sensitive } from './lessons.js';

const eventName = 'plugin:quotemem-team/card';
const local = new Set(['sensitive', 'uncertain']);
const draftKinds = new Set(['decision', 'review', 'unverified', 'conflict']);
const hash = value => createHash('sha256').update(JSON.stringify(value)).digest('hex');

// Only opaque references and reason codes go in the DSH projection. Never replay
// network writes when DSH restores a session or forks a subagent.
export function cardProjection(z, binding) {
  const card = z.object({
    id: z.string().regex(/^[a-f0-9]{32}$/), room: z.string().max(32),
    kind: z.enum([...local, ...draftKinds, 'shared', 'offline', 'changed', 'closed']),
    binding: z.string().length(64),
  }).strict();
  const viewSchema = z.array(card).max(10);
  return {
    key: 'quoteMemCards', stateVersion: 1,
    stateSchema: z.object({ inherited: z.number(), items: viewSchema }),
    init: (_, inherited) => ({ inherited, items: [] }),
    apply(state, event) {
      if (event.seq < state.inherited || !event.ignorable || event.type !== eventName) return state;
      const result = card.safeParse(event.data);
      if (!result.success) return state;
      const next = result.data;
      const items = state.items.filter(item => item.binding === next.binding && item.id !== next.id &&
        !(item.kind === next.kind && ['shared', 'offline', 'changed'].includes(next.kind)));
      if (next.kind !== 'closed') items.unshift(next);
      return { ...state, items: items.slice(0, 10) };
    },
    wire: { viewSchema, summary: false, view: state => state.items[0]?.binding === binding ? state.items : [] },
  };
}

async function saveLocal(binding, id, record) {
  const root = process.env.DSH_HOME ? resolve(process.env.DSH_HOME) : join(homedir(), '.dsh');
  const dir = join(root, 'quotemem-private', binding.slice(0, 24));
  await mkdir(dir, { recursive: true, mode: 0o700 });
  const file = hash([id, record]) + '.txt';
  try {
    await writeFile(join(dir, file), record + '\n', { flag: 'wx', mode: 0o600 });
  } catch (error) {
    if (error.code !== 'EEXIST') throw error;
  }
  return 'quotemem-private/' + binding.slice(0, 24) + '/' + file;
}

export async function installCards(ctx, config, post, hostModule) {
  const room = config.TEAM_ROOM_ID;
  const binding = hash([config.TEAM_URL, config.TEAM_WORKSPACE, room, config.TEAM_TOKEN]);
  const [{ z }, { appendPluginRecord }] = await Promise.all([hostModule('zod'), hostModule('@deepseek-ai/dsh-session')]);
  const projection = await ctx.sessionProjections.register(cardProjection(z, binding));
  const inFlight = new Set();
  const previews = new WeakMap();
  function notify(session, kind, id = randomUUID().replaceAll('-', '')) {
    if (!session || session.header?.delegationDepth) return;
    try {
      appendPluginRecord(session, eventName, { id, room, kind, binding });
    } catch {
      // The turn may have ended while the Room was responding. Do not retry a write.
    }
  }
  function captured(session, result) {
    if (result.state === 'shared') notify(session, 'shared', result.revision_id);
    else if (result.draft_id) notify(session, result.reason || 'decision', result.draft_id);
    else if (result.state === 'unavailable') notify(session, 'offline');
  }
  function localCard(session, kind, fields) {
    const id = randomUUID().replaceAll('-', '');
    const cache = previews.get(session) ?? new Map();
    cache.set(id, fields);
    if (cache.size > 10) cache.delete(cache.keys().next().value);
    previews.set(session, cache);
    notify(session, kind, id);
  }

  async function act(session, input, signal) {
    const { id, action, record } = input;
    const item = projection.stateOf(session).items.find(c => c.id === id && c.binding === binding);
    if (!item || inFlight.has(id)) throw Error('stale');
    inFlight.add(id);
    const body = { room_id: room };
    const route = 'handoffs/drafts/' + id;
    try {
      if (action === 'hide') {
        previews.get(session)?.delete(id);
        notify(session, 'closed', id);
        return {};
      }
      if (local.has(item.kind) && action === 'preview') {
        return { fields: previews.get(session)?.get(id) ?? [] };
      } else if (item.kind === 'shared' && action === 'withdraw') {
        await post('memories/' + id + '/withdraw', {}, signal);
      } else if (draftKinds.has(item.kind) && action === 'dismiss') {
        await post(route + '/dismiss', body, signal);
      } else if (draftKinds.has(item.kind) && action === 'preview') {
        const list = await post('handoffs/drafts/list', { ...body, draft_id: id }, signal);
        const draft = list.items.find(d => d.draft_id === id);
        if (!draft || draft.blocked) throw Error('stale');
        const { previous, record, review_only } = draft;
        return { previous, record, review_only };
      } else if (draftKinds.has(item.kind) && action === 'confirm') {
        if (record !== undefined) {
          if (item.kind === 'decision' || typeof record !== 'string' || sensitive(record)) throw Error('invalid');
          body.lesson_record = record;
        }
        await post(route + '/confirm', body, signal);
      } else if (local.has(item.kind) && action === 'submit') {
        if (typeof record !== 'string' || sensitive(record) || record.length > 600) throw Error('invalid');
        const result = await post('lessons/capture', { ...body, record, runner: 'none' }, signal);
        if (!result.draft_id) throw Error('stale');
        captured(session, result);
      } else if (action === 'private' && (draftKinds.has(item.kind) || local.has(item.kind))) {
        if (typeof record !== 'string' || !record.trim() || record.length > 1200 || sensitive(record)) throw Error('invalid');
        if (local.has(item.kind) && !record.replace(/^(?:问题|修复|验证|Issue|Fix|Verification)[:：]/gim, '').trim()) throw Error('invalid');
        const path = await saveLocal(binding, id, record);
        if (draftKinds.has(item.kind)) {
          try {
            await post(route + '/dismiss', body, signal);
          } catch {
            return { path, pending: true };
          }
        }
        previews.get(session)?.delete(id);
        notify(session, 'closed', id);
        return { path };
      } else throw Error('invalid');
      previews.get(session)?.delete(id);
      notify(session, 'closed', id);
      return {};
    } finally {
      inFlight.delete(id);
    }
  }

  ctx.inject(['commands'], scope => scope.commands.register({
    name: 'team-card', description: 'Review a QuoteMem-team suggestion for this session', recordInput: false,
    async handler({ agent, rawInput, signal }) {
      try {
        const result = await act(agent.session, JSON.parse(rawInput), signal);
        return { kind: 'success', text: JSON.stringify(result) };
      } catch (error) {
        const reason = error.status === 422 || error.message === 'invalid' ? 'invalid' :
          [403, 404, 409].includes(error.status) || error.message === 'stale' ? 'stale' : 'unavailable';
        return { kind: 'error', text: reason };
      }
    },
  }));
  return { notify, captured, local: localCard };
}
