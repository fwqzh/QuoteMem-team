import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';
import { runInNewContext } from 'node:vm';
import { applyPatch, blockFor, captureText, rewriteMessages, shareProposal } from '../quotemem_team/dsh_native/index.js';

test('automatic drafts are opt-in and limited to short explicit user decisions', () => {
  const config = { TEAM_ROOM_ID: 'launch', TEAM_HANDOFF_CAPTURE: '1' };
  const message = (text, kind = 'user') => ({ source: { kind }, content: [{ type: 'text', text }] });
  const decision = '【网关发布】我们决定周五上线，由小梅负责。';
  assert.equal(captureText([message(decision)], config), decision);
  assert.equal(captureText([message(decision)], { TEAM_ROOM_ID: 'launch' }), '');
  assert.equal(captureText([message(decision)], { TEAM_HANDOFF_CAPTURE: '1' }), '');
  assert.equal(captureText([message(decision, 'plugin:quotemem-team')], config), '');
  for (const input of ['建议周五上线', '我们决定周五上线吗？', '最终决定 API_KEY=sample', decision + 'a'.repeat(1000)]) {
    assert.equal(captureText([message(input)], config), '');
  }
});

test('write proposals follow the recall Room and preserve explicit scopes', () => {
  const args = Object.freeze({ key: 'launch', assertion: 'Friday' });
  assert.deepEqual(shareProposal(args, 'dfx'), { ...args, scope: 'room:dfx' });
  assert.equal(shareProposal(args).scope, 'room:team');
  assert.equal(shareProposal({ ...args, scope: 'room:ops' }, 'dfx').scope, 'room:ops');
  assert.equal(shareProposal({ ...args, scope: 'private' }, 'dfx').scope, 'private');
  assert.throws(() => shareProposal(args, 'invalid/room'), /Invalid Room/);
});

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
  let removed = false;
  let pending = true;
  const draftId = 'ac'.repeat(16);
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
      if (command === '/team-drafts') {
        const items = pending ? [{ draft_id: draftId, key: 'rollout', previous: '周二上线',
          record: '决定：周三上线', sources: [{ speaker: '小李', quote: '我们决定周三上线' }] }] : [];
        if (callLog.includes('/team-changes')) items.push({
          draft_id: 'b'.repeat(32), key: 'fix-example', discovery_kind: 'lesson', lesson_reason: 'conflict',
          review_only: true, previous: '修复：清除缓存', record: '修复：跳过缓存', sources: [{quote: '修复：跳过缓存'}],
        }, {
          draft_id: 'a'.repeat(32), key: 'handoff', change_status: 'objected', review_only: true,
          before: '周五上线', after: '反对周五上线', sources: [{speaker: '小王'}, {speaker: '小李'}],
        });
        return { ok: true, value: { result: { kind: 'success', text: JSON.stringify({
          room_id: 'ops', items, discovery_enabled: true, change_scan_enabled: true }) } } };
      }
      if (command === '/team-discover' || command === '/team-changes') {
        return { ok: true, value: { result: { kind: 'success', text: JSON.stringify({ scanned: 16, evaluated: 7, drafted: 2, has_more: true }) } } };
      }
      if (command === '/team-accept-draft ' + draftId) pending = false;
      if (command === '/team-handoff') {
        const recent = [{ key: 'release', decision: '周五发布' }];
        return { ok: true, value: { result: { kind: 'success', text: JSON.stringify({ recent }) } } };
      }
      if (command === '/team-handoff release') {
        const current = removed ? null : { decision: '周五发布', reason: '测试延期', recorded_by: 'alice',
          evidence: { source: 'meeting' }, responsibility: { owner: null, announcer: '小赵' } };
        return { ok: true, value: { result: { kind: 'success', text: JSON.stringify({
          room_id: 'ops', key: 'release', current, history: [{ revision_id: 'old', decision: '周四发布' }],
          support: [{ revision_id: 'source', speaker: 'Li', session_id: 'qa', statement: '需要复测' }],
        }) } } };
      }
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
  assert.deepEqual(callLog, ['/team-shared', '/team-drafts', `/team-receipt ${receiptId}`,
    '/team-shared', '/team-drafts', `/team-receipt ${receiptId}`]);
  assert.deepEqual(downloads, [`withdrawal-${receiptId}.json`, `withdrawal-${receiptId}.json`]);
  assert.deepEqual(JSON.parse(await blob.text()), artifact);
  const preview = JSON.stringify(render());
  for (const part of ['待确认的决策', 'ops', '确认并共享', '周二上线', '小李', '我们决定周三上线']) assert.ok(preview.includes(part));
  await button(render(), '确认并共享')();
  assert.equal(pending, false);
  assert.doesNotMatch(JSON.stringify(render()), /我们决定周三上线/);
  assert.match(JSON.stringify(render()), /可能产生费用/);
  await button(render(), '查找决策')();
  assert.equal(callLog.filter(c => c === '/team-discover').length, 1);
  assert.match(JSON.stringify(render()), /送审 7 · 新草稿 2 · 还有未扫描的消息/);
  await button(render(), '追踪变更')();
  assert.equal(callLog.filter(c => c === '/team-changes').length, 1);
  assert.match(JSON.stringify(render()), /反对周五上线/);
  assert.match(JSON.stringify(render()), /同一问题有不同修法/);
  assert.match(JSON.stringify(render()), /仅原作者或管理员/);
  assert.match(JSON.stringify(render()), /清除缓存/);
  assert.match(JSON.stringify(render()), /仅供核对/);
  assert.doesNotMatch(JSON.stringify(render()), /确认并共享/);
  await button(render(), '最近决策')();
  await button(render(), '周五发布')();
  assert.match(JSON.stringify(render()), /需要复测/);
  const input = render().children.find(child => child?.tag === 'div').children.find(child => child?.tag === 'input');
  input.props.onChange({ target: { value: 'release' } });
  await button(render(), '查看交接')();
  const card = JSON.stringify(render());
  for (const text of ['周五发布', '尚未明确', '小赵', '测试延期', '周四发布', '需要复测']) assert.ok(card.includes(text));
  removed = true;
  await button(render(), '查看交接')();
  assert.doesNotMatch(JSON.stringify(render()), /周五发布|需要复测/);
});
