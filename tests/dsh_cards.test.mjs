import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import { mkdtemp, readFile, stat, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';
import test from 'node:test';
import { safeFields } from '../quotemem_team/dsh_native/lessons.js';
import { installCards } from '../quotemem_team/dsh_native/cards.js';

const record = '问题：缓存键不一致\n修复：读取前清除空格\n验证：测试通过';
test('drop whole sensitive fields and unrelated prose from local previews', () => {
  assert.deepEqual(safeFields('extra notes\n问题：缓存键不一致\n修复：api_key=demo\n验证：通过'),
    ['缓存键不一致', '', '通过']);
  assert.deepEqual(safeFields('Fix: sk-abc\nVerification: passed'), ['', '', 'passed']);
  assert.deepEqual(safeFields('Fix: do not share'), []);
  assert.deepEqual(safeFields('Issue: x\nIssue: y\nFix: <code>'), ['', '', '']);
});

test('host projection, command isolation, personal notes, retry and revision-bound actions',
  { skip: !process.env.DSH_BIN && 'requires DSH_BIN for the host zod dependency' }, async t => {
    const home = await mkdtemp(join(tmpdir(), 'team-card-'));
    const old = process.env.DSH_HOME;
    t.after(async () => {
      if (old === undefined) delete process.env.DSH_HOME;
      else process.env.DSH_HOME = old;
      await rm(home, { recursive: true, force: true });
    });
    process.env.DSH_HOME = home;
    const host = createRequire(resolve(process.env.DSH_BIN));
    const room = 'backend';
    const id = 'a'.repeat(32);
    const session = {};
    const calls = [];
    const log = [];
    let projection, handler;
    const ctx = {
      sessionProjections: { register(definition) {
        projection = definition;
        return { stateOf: s => s.state };
      } },
      inject(_, cb) { cb({ commands: { register(command) {
        assert.equal(command.recordInput, false);
        handler = command.handler;
      } } }); },
    };
    function appendPluginRecord(s, type, data) {
      const event = { type, data, seq: log.length, ignorable: true };
      log.push(event);
      s.state = projection.apply(s.state, event);
    }
    let offline = false;
    const post = async (route, body) => {
      calls.push([route, body]);
      if (offline) throw Error('network');
      if (route === 'lessons/capture') return { state: 'pending', reason: 'unverified', draft_id: id };
      if (route === 'handoffs/drafts/list') return { items: [{ draft_id: id, record, previous: 'previous' }] };
      return {};
    };
    const api = await installCards(ctx, { TEAM_ROOM_ID: room, TEAM_TOKEN: 'test-key' }, post,
      name => name === 'zod' ? host('zod') : { appendPluginRecord });
    session.state = projection.init({}, 0);
    const act = (action, value, who = session, ref = session.state.items[0].id) =>
      handler({ agent: { session: who }, rawInput: JSON.stringify({ id: ref, action, record: value }) });
    api.local(session, 'sensitive', safeFields('Fix: api_key=demo\nVerification: passed'));
    assert.equal((await act('preview')).text, '{"fields":["","","passed"]}');
    assert.equal((await act('submit', 'api_key=demo')).kind, 'error');
    assert.equal((await act('private', 'sk-test')).kind, 'error');
    assert.equal((await act('private', record, { state: projection.init({}, 0) })).kind, 'error');
    const saved = await act('private', record);
    const file = join(home, JSON.parse(saved.text).path);
    assert.equal((await stat(file)).mode & 0o777, 0o600);
    assert.equal((await readFile(file, 'utf8')).trim(), record);
    assert.deepEqual(calls, []);
    api.local(session, 'uncertain', []);
    assert.equal((await act('submit', record)).kind, 'success');
    assert.equal(calls[0][1].runner, 'none');
    assert.equal(projection.wire.view(session.state)[0].kind, 'unverified');
    assert.equal(JSON.parse((await act('preview')).text).previous, 'previous');
    offline = true;
    assert.equal((await act('confirm')).kind, 'error');
    assert.equal(session.state.items.length, 1);
    offline = false;
    await act('confirm', record);
    assert.deepEqual(calls.at(-1), ['handoffs/drafts/' + id + '/confirm', { room_id: room, lesson_record: record }]);
    assert.equal((await act('confirm', record, session, id)).kind, 'error');
    api.captured(session, { draft_id: id });
    assert.equal((await act('confirm', record)).kind, 'error');
    await act('dismiss');
    api.captured(session, { state: 'shared', revision_id: id });
    await act('withdraw');
    assert.deepEqual(calls.at(-1), ['memories/' + id + '/withdraw', {}]);
    assert.doesNotMatch(JSON.stringify(log), /api_key|test-key|passed|空格/);
    const fork = projection.init({}, log.length);
    assert.deepEqual(log.reduce(projection.apply, fork), fork);
    assert.equal(session.state.items.length, 0);
  });
