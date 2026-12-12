import test from 'node:test';
import assert from 'node:assert/strict';
import { beforeWork } from '../quotemem_team/dsh_native/guard.js';
import { captureText } from '../quotemem_team/dsh_native/index.js';

const task = '帮我给订单服务接入 Redis 缓存';
const conflict = { requested: 'Redis', current: 'Caffeine', key: 'policy.cache.all',
  decision: '缓存统一用 Caffeine', recorded_by: 'alice', reason: '降低运维成本', revision_id: 'v1' };

test('natural decisions require a room and opt-in, and never forward secrets or direct requests', () => {
  const text = '支付模块以后交给小李维护。';
  const config = { TEAM_ROOM_ID: 'backend', TEAM_DECISION_GUARD: '1' };
  const user = text => [{ source: {kind: 'user'}, content: [{type: 'text', text}] }];
  assert.equal(captureText(user(text), config), text);
  assert.equal(captureText(user(text), { TEAM_ROOM_ID: 'backend' }), '');
  assert.equal(captureText(user(text), { TEAM_DECISION_GUARD: '1' }), '');
  for (const value of ['请改用 MySQL', '以后统一用 Redis 吗？', '以后统一用 MySQL，密码是 test', '不要分享。' + text]) {
    assert.equal(captureText(user(value), config), '');
  }
});

function trial(option, latest = conflict) {
  const checks = [];
  const args = {
    room: 'backend', task, agent: {}, unavailable() {},
    post: async (route, body) => {
      assert.equal(route, 'handoffs/check');
      checks.push(body);
      return { conflict: checks.length === 1 ? conflict : latest };
    },
    ask: async ({questions: [question]}) => {
      assert.ok(question.detail.includes('降低运维成本'));
      assert.ok(question.detail.includes('帮我给订单服务接入 Caffeine 缓存'));
      if (option === -1) throw Error('no interface');
      return { answers: [{id: question.id, selected: [question.options[option].label]}] };
    },
  };
  return { args, checks };
}

test('follow or override once after a fresh revision check, never mutate the policy', async () => {
  for (const option of [0, 1]) {
    const {args, checks} = trial(option);
    assert.equal(await beforeWork(args), option === 0 ? task.replace('Redis', 'Caffeine') : task);
    assert.deepEqual(checks, Array(2).fill({room_id: 'backend', task}));
  }
});

test('stop on cancellation, no UI, stale decision or withdrawn evidence', async () => {
  for (const option of [2, -1]) assert.equal(await beforeWork(trial(option).args), null);
  for (const next of [null, { ...conflict, revision_id: 'v2' }, { ...conflict, current: 'MySQL' }]) {
    assert.equal(await beforeWork(trial(1, next).args), null);
  }
  const {args} = trial(0);
  args.ask = async () => ({ answers: [{ id: 'team-decision', custom: 'yes', selected: [] }] });
  assert.equal(await beforeWork(args), null);
});

test('unrelated work is silent and a missing service does not masquerade as a passed check', async () => {
  const {args, checks} = trial(0);
  for (const message of ['帮我修复表单', 'Redis 是什么？', '缓存统一改用 Caffeine']) {
    assert.equal(await beforeWork({ ...args, task: message }), message);
  }
  assert.equal(checks.length, 0);
  let warned = false;
  const result = await beforeWork({ ...args, post: async () => { throw Error(); }, unavailable: () => warned = true });
  assert.equal(result, task);
  assert.equal(warned, true);
});
