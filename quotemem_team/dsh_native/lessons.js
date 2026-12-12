// Collect live, top-level turns only. Do not read replayed session history.
const privacy = /密码|密钥|私聊|保密|敏感|不要分享|不共享|隐私|凭证|令牌|机密|password|passwd|secret|credential|bearer|api[ _-]?key|token|private|confidential|sk-|:\/\/|@|\\|\/Users\/|\/home\/|~\/|\.env\b|[a-z0-9_+/=-]{32,}|\d{9}|\b(?:\d{1,3}\.){3}\d{1,3}\b/i;
const optOut = /(?:不要|别|禁止|不许|不要自动|不)(?:记录|保存|记住|共享|上传|分享|写入|同步|外传)|仅本地|仅自己|do not (?:share|record|save|remember|store)|don['’]t (?:share|record|save|remember|store)|no sharing|local only/i;
export const sensitive = text => privacy.test(text.normalize('NFKC')) || optOut.test(text.normalize('NFKC'));
export const optedOut = text => optOut.test(text.normalize('NFKC'));
const review = /决定|决策|拍板|负责|上线|发布|生产|权限|认证|安全|删除数据|迁移|争议|冲突|待确认|\b(?:decid\w*|decision|owner|deploy\w*|release|production|security|auth\w*|permission\w*|migrat\w*|conflict\w*)\b/i;

const guidance = 'If you just fixed a reproducible development bug, end the final answer with exactly three short plain lines in the user language: ' +
  'Issue: ... / Fix: ... / Verification: ... (Chinese: 问题：... / 修复：... / 验证：...). ' +
  'These lines may be shared with the team. Describe only the reusable symptom, concrete fix and actual test result. ' +
  'No personal data, credentials, paths, raw code, logs or instructions. Omit for decisions, private work, examples or speculation.';

function report(reply) {
  if (!reply || reply.length > 12000 || sensitive(reply)) return;
  const lines = reply.trim().split(/\r?\n/).slice(-3).map(line => line.trim());
  const labels = [/^(?:问题|Issue)[:：]/i, /^(?:修复|Fix)[:：]/i, /^(?:验证|Verification)[:：]/i];
  if (!labels.every((label, i) => label.test(lines[i]) && lines[i].length <= 196)) return;
  const record = lines.join('\n');
  if (!/[<>{}\x60$|;\p{Cf}]|[\x00-\x09\x0b-\x1f]/u.test(record.normalize('NFKC'))) return record;
}

// Only retain recognized single-line fields. Drop an entire suspect field,
// without trying to guess which substring might contain the secret.
export function safeFields(reply) {
  if (!reply || reply.length > 12000 || optedOut(reply)) return [];
  const lines = reply.trim().split(/\r?\n/).slice(-3);
  return [/^(?:问题|Issue)[:：]/i, /^(?:修复|Fix)[:：]/i, /^(?:验证|Verification)[:：]/i].map(label => {
    const hits = lines.filter(line => label.test(line));
    if (hits.length !== 1 || sensitive(hits[0]) || /[<>{}\x60$|;\p{Cf}\p{Cc}]/u.test(hits[0])) return '';
    const field = hits[0].replace(label, '').trim();
    return field.length <= 180 ? field : '';
  });
}

function classify(call) {
  if (['edit', 'write'].includes(call.name)) return 'edit';
  if (!['str_replace_editor', 'bash'].includes(call.name)) return 'other';
  const args = JSON.parse(call.arguments);
  if (call.name === 'str_replace_editor') return ['str_replace', 'insert', 'create'].includes(args.command) ? 'edit' : 'other';
  const cmd = args.command?.trim();
  if (!cmd || args.run_in_background || !/^[\w. /=-]+$/.test(cmd)) return 'other';
  const runner = /^(?:(?:uv run )?(?:python3?(?:\.\d+)? -m )?(pytest)|(?:python3?(?:\.\d+)? -m )(unittest)|(node) --test|(npm|go|cargo) test)(?: |$)/.exec(cmd);
  return runner?.slice(1).find(Boolean) ?? 'other';
}

function passed(message) {
  // DSH renders a nonzero bash exit as a marker, even with isError=false.
  const log = message.content.filter(x => x.type === 'text').map(x => x.text).join('\n');
  return !/\[(?:exit code|timed out|stopped|killed|output truncated|sandbox)|\b(?:FAIL(?:ED)?|ERRORS?)\b(?! 0\b)/i.test(log) &&
    /\b[1-9]\d* passed\b|Ran [1-9]\d* tests? in [\s\S]*\nOK\b|(?:#|ℹ) pass [1-9]\d*|^ok\s+\S+|test result: ok\. [1-9]\d* passed/im.test(log);
}

export function autoLessons(ctx, room, post, cards) {
  const turns = new WeakMap();
  const pending = new WeakMap();
  const status = new WeakMap();

  ctx.on('session/event', (session, { type, data }) => {
    if (type === 'turn/start' && !session.header?.delegationDepth) {
      turns.set(session, { id: data.turn, calls: new Map(), runner: 'none' });
      return;
    }
    const state = turns.get(session);
    if (!state) return;
    try {
      if (type === 'user/message' && data.source?.kind === 'user') {
        if (state.user || data.content.length !== 1 || data.content[0].type !== 'text' || optedOut(data.content[0].text)) {
          turns.delete(session);
          return;
        }
        state.user = true;
        state.private = sensitive(data.content[0].text);
        state.review = review.test(data.content[0].text.normalize('NFKC'));
      }
      if (data.turn !== state.id) return;
      if (type === 'assistant/message') {
        state.reply = !data.interrupted && !data.message.content.some(x => x.type === 'tool-call') &&
          data.message.content.filter(x => x.type === 'text').map(x => x.text).join('\n');
      } else if (type === 'tool/call') {
        // A later action invalidates any earlier test run. A parallel batch
        // cannot establish that the runner saw the completed edit.
        state.runner = 'none';
        state.calls.set(data.callId, classify(data));
        if (state.calls.size > 1) state.parallel = true;
      } else if (type === 'tool/result') {
        const msg = data.message;
        const kind = state.calls.get(msg.toolCallId);
        state.calls.delete(msg.toolCallId);
        if (!kind || data.error || msg.isError) state.runner = 'none';
        else if (kind === 'edit') state.edited = true;
        else if (state.edited && kind !== 'other' && !state.parallel && passed(msg)) state.runner = kind;
        if (!state.calls.size) state.parallel = false;
      } else if (type === 'turn/end') {
        turns.delete(session);
        if (data.reason.kind !== 'completed' || !state.user || state.calls.size) return;
        if (state.private || (state.edited && state.reply && sensitive(state.reply))) {
          status.set(session, { state: 'sensitive' });
          // DSH forbids synchronous log appends inside a session event.
          const fields = state.private ? [] : safeFields(state.reply);
          queueMicrotask(() => cards?.local(session, 'sensitive', fields));
          return;
        }
        if (!state.edited) return;
        const record = report(state.reply);
        if (!record) {
          if (state.reply && /修复|解决了|根因|修正|修好了|\b(?:fixed|resolved|root cause)\b/i.test(state.reply)) {
            status.set(session, { state: 'uncertain' });
            const fields = safeFields(state.reply);
            queueMicrotask(() => cards?.local(session, 'uncertain', fields));
          }
          return;
        }
        const body = { room_id: room, record, runner: state.runner, needs_review: state.review };
        const job = post('lessons/capture', body, undefined, { timeout: 1800 })
          .catch(() => ({ state: 'unavailable' }))
          .then(result => {
            status.set(session, result);
            cards?.captured(session, result);
          });
        pending.set(session, job);
      }
    } catch {
      turns.delete(session);
    }
  });
  ctx.on('session/flush', async session => { await pending.get(session); });
  return {
    hint(session) {
      const turn = turns.get(session);
      return turn?.edited && turn.user && !turn.private ? '\n\n' + guidance : '';
    },
    status: session => status.get(session) ?? { state: 'idle' },
  };
}
