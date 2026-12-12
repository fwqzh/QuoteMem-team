import assert from 'node:assert/strict';
import test from 'node:test';
import { autoLessons } from '../quotemem_team/dsh_native/lessons.js';
import { captureText } from '../quotemem_team/dsh_native/index.js';

const record = '问题：网关缓存重复命中\n修复：读取时去掉多余空格\n验证：回归测试通过';

function trial({ offline = false } = {}) {
  const hooks = {};
  const calls = [];
  const api = autoLessons({ on: (name, handler) => { hooks[name] = handler; } }, 'backend', async (route, body) => {
    if (offline) throw Error('offline');
    calls.push({ route, body });
    return { state: body.runner === 'none' ? 'pending' : 'shared' };
  });
  const session = {};
  const emit = (type, data = {}) => hooks['session/event'](session, { type, data: { turn: 4, ...data } });
  const start = (text = '请修复网关缓存', kind = 'user') => {
    emit('turn/start');
    emit('user/message', { source: { kind }, content: [{ type: 'text', text }] });
  };
  const call = (name, command = '', callId = 'one') =>
    emit('tool/call', { name, arguments: JSON.stringify({ command }), callId });
  const result = (text = '', isError = false, toolCallId = 'one') =>
    emit('tool/result', { message: { toolCallId, isError, content: [{ type: 'text', text }] } });
  const edit = () => { call('edit'); result('mock diff'); };
  const run = (log = '3 passed in 1s', command = 'pytest -q') => { call('bash', command); result(log); };
  const end = async (text = record, kind = 'completed', interrupted = false) => {
    emit('assistant/message', { message: { content: [{ type: 'thinking', text: 'never post' }, { type: 'text', text }] }, interrupted });
    emit('turn/end', { reason: { kind } });
    await hooks['session/flush'](session);
  };
  return { api, session, start, call, result, edit, run, end, calls };
}

test('send just the three summary lines after a successful edit and a subsequent test', async () => {
  const t = trial();
  t.start();
  assert.equal(t.api.hint(t.session), '');
  t.edit();
  assert.ok(t.api.hint(t.session));
  t.run();
  await t.end('已处理。\n' + record);
  assert.deepEqual(t.calls, [{ route: 'lessons/capture', body: { room_id: 'backend', record, runner: 'pytest', needs_review: false } }]);
  assert.equal(t.api.hint(t.session), '');
  t.start();
  await t.end();
  assert.equal(t.calls.length, 1);
});

test('skip aborted, truncated, sensitive, non-user, unedited, and interrupted turns', async () => {
  for (const kind of ['aborted', 'max-tokens', 'error', 'completed']) {
    const t = trial();
    t.start(); t.edit(); t.run();
    await t.end(record, kind, kind === 'completed');
    assert.equal(t.calls.length, 0);
  }
  for (const text of ['不要分享这个任务', '私聊', 'do not share', 'api_key=demo', 'secret', 'ｓｋ-abc', 'foo@example.com']) {
    const t = trial();
    t.start(text); t.edit(); t.run(); await t.end();
    t.start(); t.edit(); t.run(); await t.end(text + '\n' + record);
    assert.equal(t.calls.length, 0);
  }
  const t = trial();
  t.start('fix', 'runtime-context'); t.edit(); t.run(); await t.end();
  t.start(); t.run(); await t.end();
  t.start(); t.call('edit'); t.result('', true); t.run(); await t.end();
  t.start(); t.edit(); t.run(); await t.end('没有修复');
  t.session.header = { delegationDepth: 1 };
  t.start(); t.edit(); t.run(); await t.end();
  assert.equal(t.calls.length, 0);
});

test('test failures, stale runs, concurrent edits, fake commands and ambiguous results only draft', async () => {
  for (const work of [
    t => t.run('3 passed\n[exit code: 1]'), t => t.run('1 passed\n[timed out after 10ms]'),
    t => t.run('0 passed'), t => t.run('1 failed 2 passed'), t => t.run('1 passed', 'pytest || true'),
    t => t.run('3 passed', 'echo 3 passed'), t => { t.run(); t.edit(); },
    t => { t.call('edit'); t.call('bash', 'pytest', 'two'); t.result(); t.result('3 passed', false, 'two'); },
  ]) {
    const t = trial();
    t.start(); t.edit(); work(t); await t.end();
    assert.equal(t.calls[0].body.runner, 'none');
  }
});

test('decisions stay private and service failures do not fail the turn', async () => {
  const t = trial();
  t.start('团队决定改动网关'); t.edit(); t.run(); await t.end();
  assert.equal(t.calls[0].body.needs_review, true);
  const text = '最终决定周五上线。';
  assert.equal(captureText([{source: {kind: 'user'}, content: [{type: 'text', text}]}],
    { TEAM_ROOM_ID: 'launch', TEAM_AUTO_LESSONS: '1' }), text);
  const offline = trial({ offline: true });
  offline.start(); offline.edit(); offline.run(); await offline.end();
  assert.equal(offline.api.status(offline.session).state, 'unavailable');
});
