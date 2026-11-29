import assert from 'node:assert/strict';
import test from 'node:test';
import { applyPatch, rewriteMessages } from '../quotemem_team/dsh_native/index.js';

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

test('refuse a partial or stale context patch instead of serving old items', () => {
  const view = { context_id: 'view', generation: 3, items: [{ revision_id: 'old' }] };
  const delta = { context_id: 'view', base_generation: 3, generation: 4, remove: ['old'], upsert: [], order: [] };
  assert.deepEqual(applyPatch(view, delta).items, []);
  assert.throws(() => applyPatch(view, { ...delta, base_generation: 2 }), /generation/);
  assert.throws(() => applyPatch(view, { ...delta, remove: [] }), /Incomplete/);
});
