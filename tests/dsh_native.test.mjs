import assert from 'node:assert/strict';
import { mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import test from 'node:test';
import { runInNewContext } from 'node:vm';
import { apply, applyPatch, blockFor, rewriteMessages } from '../quotemem_team/dsh_native/index.js';

test('replace shared data and retain personal QuoteMem and unrelated runtime sections', () => {
  const message = (kind, text) => ({ source: { kind }, content: [{ type: 'text', text }] });
  const createUserMessage = value => value;
  const personal = message('plugin:quotemem', 'PERSONAL_REFERENCE');
  const user = message('user', 'USER_INPUT');
  const previous = message('runtime-context', 'OLD_RUNTIME');
  previous.source.sections = [
    { name: 'working-directory:current', text: 'WORKING_FOLDER' },
    { name: 'quotemem-team:shared-memory', text: 'OLD_SHARED' },
  ];
  const rewritten = rewriteMessages([personal, user, previous, message('plugin:quotemem-team', 'OLD_SHARED')],
                                    'CURRENT_SHARED', createUserMessage);
  assert.equal(rewritten[0], personal);
  assert.equal(rewritten[1], user);
  assert.equal(rewritten.filter(row => row.source.kind === 'plugin:quotemem-team').length, 1);
  const wire = JSON.stringify(rewritten);
  assert.match(wire, /WORKING_FOLDER/);
  assert.match(wire, /CURRENT_SHARED/);
  assert.doesNotMatch(wire, /OLD_SHARED/);
});

test('label recalled revisions with matching current state without repeating their text', () => {
  const view = { context_id: 'view', generation: 2, items: [
    { key: 'launch', memory_id: 'launch-memory', revision_id: 'launch-1', assertion: 'Launch on Aug 10' },
    { key: 'review', memory_id: 'review-memory', revision_id: 'review-1', assertion: 'Review agenda' },
  ] };
  const text = blockFor(view, { states: [
    { key: 'launch', current: { revision_id: 'launch-1', assertion: 'Launch on Aug 10', kind: 'decision',
      author: 'alice', valid_from_seq: 9 }, history: [{ assertion: 'old launch' }] },
    { key: 'review', current: { revision_id: 'review-2', assertion: 'Different snapshot', author: 'bob' } },
    { key: 'unrelated', current: { revision_id: 'unrelated-1', assertion: 'Off-topic state' } },
    { key: 'withdrawn', current: null, history: [{ assertion: 'gone' }] },
  ] });
  assert.match(text, /current state/);
  assert.equal(text.match(/Launch on Aug 10/g).length, 1);
  assert.match(text, /"valid_from_seq":9/);
  assert.doesNotMatch(text, /Off-topic state|unrelated|Different snapshot|review-2/);
  assert.doesNotMatch(text, /withdrawn/);
  assert.doesNotMatch(text, /"history"/);
  assert.match(blockFor(view), /shared memory/);
  assert.doesNotMatch(blockFor(view), /current state/);
});

test('refuse a partial or stale context patch instead of serving old items', () => {
  const view = { context_id: 'view', generation: 3, items: [{ revision_id: 'old' }] };
  const delta = { context_id: 'view', base_generation: 3, generation: 4, remove: ['old'], upsert: [], order: [] };
  assert.deepEqual(applyPatch(view, delta).items, []);
  assert.throws(() => applyPatch(view, { ...delta, base_generation: 2 }), /generation/);
  assert.throws(() => applyPatch(view, { ...delta, remove: [] }), /Incomplete/);
});

test('forward a decision query through the native state tool', async t => {
  const host = mkdtempSync(join(tmpdir(), 'team-dsh-state-'));
  const before = process.env.DSH_INSTALL_DIR;
  process.env.DSH_INSTALL_DIR = host;
  t.after(() => {
    rmSync(host, { recursive: true, force: true });
    if (before === undefined) delete process.env.DSH_INSTALL_DIR;
    else process.env.DSH_INSTALL_DIR = before;
  });
  for (const [name, source] of [
    ['dsh-tools', 'export const defineTool = spec => spec;'],
    ['dsh-llm', 'export const createUserMessage = x => x; export const isAgentLoopRequest = () => true; export const markAgentLoopRequest = x => x;'],
  ]) {
    const module = join(host, 'node_modules', '@deepseek-ai', name);
    mkdirSync(module, { recursive: true });
    writeFileSync(join(module, 'package.json'), JSON.stringify({ type: 'module', main: 'index.js' }));
    writeFileSync(join(module, 'index.js'), source);
  }
  const registered = new Map();
  const requests = [];
  t.mock.method(globalThis, 'fetch', async (url, init) => {
    requests.push([url, JSON.parse(init.body)]);
    return { ok: true, json: async () => ({ states: [{ key: 'migration' }] }) };
  });
  await apply({ on() {}, inject() {}, tools: { register: spec => registered.set(spec.name, spec) } }, {
    TEAM_URL: 'http://127.0.0.1:8042', TEAM_WORKSPACE: 'test', TEAM_TOKEN: 'fixture', TEAM_ROOM_ID: 'backend',
  });
  const tool = registered.get('memory_state');
  assert.equal(tool.parameters.query.type, 'string');
  const response = await tool.execute({ query: 'earlier tungsten queue', at_seq: 22 }, {});
  assert.deepEqual(JSON.parse(response.result), { states: [{ key: 'migration' }] });
  assert.deepEqual(requests, [['http://127.0.0.1:8042/v1/workspaces/test/states', {
    limit: 10, history: false, query: 'earlier tungsten queue', at_seq: 22, room_id: 'backend',
  }]]);
});

test('open a fresh shared panel and download its persisted withdrawal receipt', async () => {
  const receiptId = 'aa'.repeat(16);
  const artifact = { receipt_id: receiptId, stage: 'upstream_needs_review', segments: [] };
  const callLog = [];
  const downloads = [];
  let bundle;
  let component;
  let strings;
  let blob;
  let clipboard;
  let states;
  let cursor;
  const react = {
    createElement(tag, props, ...children) { return { tag, props, children }; },
    useState(initial) {
      const index = cursor++;
      if (!(index in states)) states[index] = initial;
      return [states[index], value => { states[index] = value; }];
    },
  };
  runInNewContext(readFileSync(new URL('../quotemem_team/dsh_native/client.js', import.meta.url), 'utf8'), {
    window: { __ModuleLoader__: { load: value => { bundle = value; } } },
    navigator: { clipboard: { writeText: async value => { clipboard = value; } } },
    Blob,
    URL: { createObjectURL: value => { blob = value; return 'blob:test'; }, revokeObjectURL() {} },
    document: { createElement: () => ({ click() { downloads.push(this.download); } }) },
    setTimeout,
  });
  bundle.factory(() => react).apply({
    effect: initialize => initialize(),
    locale: { register: (_, locales) => { strings = locales.zh; }, bind: () => key => strings[key] },
    slots: { inject: (_, register) => register(), register: (_, panel) => { component = panel; } },
    remote: { commands: { async execute(_, command) {
      callLog.push(command);
      const value = command === '/team-shared' ? { items: [{
        key: 'decision', revision_id: 'bb'.repeat(16), scope: 'room:team', state: 'withdrawn',
        withdrawal_receipt: { ...artifact, reason_code: 'quotemem_revision_changed' },
      }] } : artifact;
      return { ok: true, value: { result: { kind: 'success', text: JSON.stringify(value) } } };
    } } },
  });

  const render = () => {
    cursor = 0;
    return component({ useSession: selector => selector({ sessionId: 'session' }) });
  };
  function button(tree, label) {
    if (tree?.tag === 'button' && tree.children.includes(label)) return tree.props.onClick;
    const children = Array.isArray(tree) ? tree : tree?.children ?? [];
    return children.map(child => button(child, label)).find(Boolean);
  }
  for (let mount = 0; mount < 2; mount++) {
    states = [];
    render().props.onToggle({ currentTarget: { open: true } });
    await new Promise(resolve => setImmediate(resolve));
    const panel = render();
    assert.match(JSON.stringify(panel), /上游需要人工核对/);
    assert.match(JSON.stringify(panel), /QuoteMem 的记忆版本已变化/);
    await button(panel, '复制回执 ID')();
    assert.equal(clipboard, receiptId);
    await button(panel, '导出回执 JSON')();
  }
  assert.deepEqual(callLog, ['/team-shared', `/team-receipt ${receiptId}`, '/team-shared', `/team-receipt ${receiptId}`]);
  assert.deepEqual(downloads, [`withdrawal-${receiptId}.json`, `withdrawal-${receiptId}.json`]);
  assert.deepEqual(JSON.parse(await blob.text()), artifact);
});
