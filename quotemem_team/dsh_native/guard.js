// Only the native user-question service can choose an exception. Nothing in
// the model tool surface can approve a conflict or change a Room decision.
const tech = /redis|caffeine|memcached|valkey|postgres|mysql|sqlite|mariadb|mongodb|kafka|rabbitmq|pulsar|rocketmq|rest\b|restful|graphql|grpc|单体|微服务|monolith|microservices/i;
const literal = /^(?:redis|caffeine|memcached|valkey|postgres(?:ql)?|mysql|sqlite|mariadb|mongodb|kafka|rabbitmq|pulsar|rocketmq|rest(?:ful)?|graphql|grpc|单体|微服务|monolith|microservices)$/i;
const work = /帮我|^请|接入|集成|新增|搭建|实现|开发|部署|安装|配置|添加|重写|建表|引入|^(?:给|为|把|将|用|使用)|^(?:please |help me )?(?:add|use|install|set up|integrate|implement|configure|deploy|build|replace|switch|migrate)\b/i;
const rule = /统一|采用|选用|改用|换成|切换到|改为|改成|改由|改到|定在|推迟到|提前到|调整到|以后|今后|从现在起|后续|交给|由.+负责|不再使用|不要再用|不做微服务|(?:缓存|数据库|队列|架构|接口|存储)(?:层)?(?:使用|用|走)|\b(?:standardiz\w* on|standardise on|will use|now use|switch(?:ed|ing) to|we (?:use|chose|adopted)|from now on|going forward)\b/i;
const implicit = /已批准|达成一致|就按|延期至|定下来|以.+为准|不再|一致通过|\b(?:approved|signed off|settled on|moving forward with|replaced|no longer|agreed|will own|finalized)\b/i;
export function naturalSignal(text, semantic) {
  return !/^(?:请|帮我|麻烦|please\b|can you\b)|[?？]/i.test(text) &&
    (rule.test(text) || (semantic && implicit.test(text)));
}

export async function beforeWork({ task, room, agent, signal, post, ask, unavailable, changed }) {
  const input = task.trim();
  if (!input || input.length > 2000 || !tech.test(input) || !work.test(input) || /[?？]/.test(input)) return task;
  const check = () => post('handoffs/check', { room_id: room, task: input }, signal, { timeout: 1500 });
  let conflict;
  try {
    ({ conflict } = await check());
  } catch {
    // Best-effort before a conflict is known. Never silently allow an
    // already detected mismatch on a failed recheck.
    if (signal?.aborted) return null;
    unavailable();
    return task;
  }
  if (!conflict) return task;
  const { requested, current, decision, reason, recorded_by, revision_id } = conflict;
  if (!literal.test(requested) || !literal.test(current) || typeof revision_id !== 'string' ||
      !task.includes(requested) || task.indexOf(requested) !== task.lastIndexOf(requested)) return null;
  const replacement = task.replace(requested, current);
  const zh = /[\u3400-\u9fff]/.test(task);
  const id = 'team-decision';
  const follow = zh ? '遵循团队方案' : 'Follow team decision';
  const once = zh ? '仅本次按原要求' : 'Keep my request this time';
  const stop = zh ? '暂停任务' : 'Stop task';
  const detail = [decision, reason, recorded_by && (zh ? '记录人　' : 'Recorded by ') + recorded_by,
    (zh ? '采用团队方案后的任务　' : 'Revised task　') + replacement].filter(Boolean)
    .map(value => value.replace(/[\r\n]/g, ' ').replace(/([\\`*_{}[\]()<>!|])/g, '\\$1')).join('\n\n');
  const question = zh ? '团队当前采用 ' + current + '，这次仍要使用 ' + requested + ' 吗？'
    : 'The team uses ' + current + '. Use ' + requested + ' for this task?';
  let answer;
  try {
    answer = await ask({ agent, signal, questions: [{ id, header: 'QuoteMem · ' + room, question, detail,
      options: [follow, once, stop].map(label => ({ label })) }] });
  } catch {
    if (!signal?.aborted) console.error('[QuoteMem-team] ' + question + ' ' + stop);
    return null;
  }
  const selection = answer?.answers?.find(row => row.id === id);
  if (signal?.aborted || selection?.custom || selection?.selected?.length !== 1) return null;
  const [choice] = selection.selected;
  if (![follow, once].includes(choice)) return null;
  try {
    const latest = (await check()).conflict;
    if (signal?.aborted || latest?.revision_id !== revision_id || latest.current !== current ||
        latest.requested !== requested || latest.key !== conflict.key) {
      if (!signal?.aborted) {
        changed?.();
        console.error('[QuoteMem-team] Decision changed. Please submit the task again.');
      }
      return null;
    }
    return choice === once ? task : replacement;
  } catch {
    unavailable();
    return null;
  }
}
