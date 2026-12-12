window.__ModuleLoader__.load({
  id: '@local/quotemem-team-native',
  factory(require) {
    const React = require('react');
    const h = React.createElement;
    const namespace = 'quotemem-team-native';
    const en = {
      decision: 'Review a team decision', shared: 'Fix shared', offline: 'Team service unavailable. Check Shared memory.',
      readOnlyDecision: 'Only the original author or an administrator can change this decision.',
      changed: 'The decision changed during review. Task stopped. Check the new decision and submit again.',
      sensitive: 'Possible sensitive information', uncertain: 'Keep a note about this fix?',
      safeNote: 'Capture skipped. Suspect fields were removed. Check the remaining text before sending.',
      incomplete: 'No complete summary. Add a reusable fix or skip it.', later: 'Later', openCard: 'Review',
      redacted: 'Prepare safe text', private: 'Save on this device', edit: 'Edit', checkText: 'Preview',
      submit: 'Send private draft', cancel: 'Cancel', skip: 'Close', queue: 'Memory suggestions',
      currentFix: 'Current', draftFix: 'Suggested', myDevice: 'Saved under DSH_HOME',
      stillPending: 'Local copy saved. The private draft still needs dismissal.', template: 'Issue: \nFix: \nVerification: ',
      invalid: 'Check the three lines, keep the original issue and remove sensitive details.',
      stale: 'No actionable draft. Check Shared memory.', removed: 'Withdrawn', skipped: 'Dismissed',
      sent: 'Private draft submitted for your review.', pendingNote: 'Only you can see this draft.',
      location: 'Local notes are plain text on the DSH host.', edited: 'Share edited fix',
      changes: 'Trace changes', changeNote: 'Sends up to 5 messages and up to 5 earlier messages per candidate to the model. Charges may apply.',
      before: 'Earlier statement', after: 'Later statement', proposedChange: 'Proposal', objected: 'Objection',
      adopted: 'Potential replacement', noApproval: 'For review only. This cannot update the current decision.',
      discover: 'Find decisions', modelNote: 'Sends up to 12 of your imported messages plus preceding turns to the configured model. Charges may apply.',
      scanned: 'Scanned', evaluated: 'Sent', drafted: 'New drafts', more: 'More messages remain.', semantic: 'Model suggestion',
      drafts: 'My drafts', approveDraft: 'Confirm and share', dismissDraft: 'Dismiss',
      conflict: 'Different fix for the same issue', unverified: 'Tests not verified', review: 'Check this fix before sharing',
      readOnlyFix: 'Only the author or an administrator can replace this fix.', sharedFix: 'Fix shared.',
      preview: 'Quoted messages', previous: 'Replaces', newDecision: 'New decision', approved: 'Decision shared.',
      blockedDraft: 'The source, decision or access changed. Dismiss this draft and check the latest record.',
      draftOutage: 'Drafts unavailable. Refresh to retry.', reviewOnly: 'Only you see this draft. Check the room and wording.',
      handoff: 'Team handoff', lookup: 'Look up', recent: 'Recent decisions', key: 'Decision key', unknown: 'Unassigned or unknown',
      missing: 'No visible current decision.', reason: 'Reason', past: 'Earlier decisions', support: 'Source statements',
      owner: 'Owner', reviewer: 'Reviewer', backup: 'Backup', announcer: 'Announcer', recorded: 'Recorded by',
      title: 'Shared memory', refresh: 'Refresh', readers: 'Context deliveries', confirm: 'Confirm',
      withdraw: 'Withdraw', empty: 'No shared versions.', nobody: 'No deliveries to other members.',
      proposed: 'Proposed', confirmed: 'Confirmed', withdrawn: 'Withdrawn', superseded: 'Superseded',
      unavailable: 'Shared memory could not be loaded.', receipt: 'Withdrawal receipt',
      copyReceipt: 'Copy receipt ID', copied: 'Receipt ID copied.', exportReceipt: 'Export receipt JSON',
      local_retracted: 'Withdrawn from Team', upstream_pending: 'Waiting for QuoteMem',
      upstream_confirmed: 'QuoteMem confirmed', upstream_unavailable: 'No longer available from QuoteMem',
      upstream_skipped: 'Upstream step skipped', upstream_failed: 'Upstream retry scheduled',
      upstream_needs_review: 'Upstream needs attention', retryAt: 'Retry eligible at',
      quotemem_revision_changed: 'The QuoteMem revision changed.',
      missing_quotemem_token: 'The service needs a QuoteMem credential.',
      quotemem_authorization_failed: 'QuoteMem denied the request.',
      quotemem_unavailable: 'QuoteMem is temporarily unavailable.',
      quotemem_rejected_request: 'QuoteMem rejected the request.',
      quotemem_forget_prepare_unavailable: 'QuoteMem did not return a confirmation request.',
      quotemem_forget_not_verified: 'QuoteMem did not verify the operation.',
      invalid_quotemem_url: 'The configured QuoteMem address is invalid.',
    };
    const zh = {
      decision: '有一条团队决策待确认', shared: '已自动共享修复经验', offline: '团队服务暂不可用，请核对共享记忆。',
      readOnlyDecision: '只有原作者或管理员可以更改这条决定。',
      changed: '确认期间团队决定有变，任务已暂停。请核对最新决定后重新提交。',
      sensitive: '可能包含敏感信息', uncertain: '要保留这次修复经验吗？',
      safeNote: '已跳过自动记录，疑似敏感字段已清空。提交前请核对其余内容。',
      incomplete: '没有提取到完整摘要。可以补充可复用的修法，或直接忽略。', later: '稍后', openCard: '核对内容',
      redacted: '填写脱敏摘要', private: '仅存本机', edit: '编辑', checkText: '预览',
      submit: '提交个人草稿', cancel: '取消', skip: '关闭', queue: '记忆提醒',
      currentFix: '当前版本', draftFix: '待确认版本', myDevice: '已保存到 DSH_HOME 下的',
      stillPending: '已保存本机副本，个人草稿仍待忽略。', template: '问题：\n修复：\n验证：',
      invalid: '请核对三行格式，保留原问题，移除敏感信息。', stale: '没有可操作的草稿，请核对共享记忆。',
      removed: '已撤回', skipped: '已忽略', sent: '已提交个人草稿，确认后才会共享。', pendingNote: '这条草稿只有你可见。',
      location: '本机笔记以明文保存在运行 DSH 的设备上。', edited: '确认共享修改版',
      changes: '追踪变更', changeNote: '每次最多发送 5 条候选消息及各自最多 5 条历史原话给模型，可能产生费用。',
      before: '先前说法', after: '后续说法', proposedChange: '变更提议', objected: '有人反对',
      adopted: '待核实的定案', noApproval: '仅供核对，不能用这条记录更新当前决定。',
      discover: '查找决策', modelNote: '每次最多把你导入的 12 条候选消息和各自的上一条对话发给已配置的模型，可能产生费用。',
      scanned: '已扫描', evaluated: '送审', drafted: '新草稿', more: '还有未扫描的消息。', semantic: '模型建议',
      drafts: '待确认的决策和修复经验', approveDraft: '确认并共享', dismissDraft: '忽略',
      conflict: '同一问题有不同修法', unverified: '未能核实测试结果', review: '这条修复经验需要核对',
      readOnlyFix: '仅原作者或管理员可替换这条经验。', sharedFix: '已共享修复经验。',
      preview: '查看原话', previous: '将替换', newDecision: '新增决策', approved: '已共享到当前房间。',
      blockedDraft: '原话、版本或权限已变化。请忽略这条草稿，重新核对最新记录。',
      draftOutage: '暂时无法读取交接草稿，请刷新重试。', reviewOnly: '草稿仅自己可见。请核对房间、原话和分工。',
      handoff: '团队交接', lookup: '查看交接', recent: '最近决策', key: '决策标识', unknown: '尚未明确',
      missing: '没有可见的当前决策。', reason: '原因', past: '历史决策', support: '相关原话',
      owner: '负责人', reviewer: '复核人', backup: '备份负责人', announcer: '公布人', recorded: '记录人',
      title: '共享记忆', refresh: '刷新', readers: '已提供给', confirm: '确认', withdraw: '撤回',
      empty: '暂无已提交的共享版本。', nobody: '暂未向其他成员提供。',
      proposed: '待确认', confirmed: '已确认', withdrawn: '已撤回', superseded: '已替换',
      unavailable: '无法读取共享记忆。', receipt: '撤回回执',
      copyReceipt: '复制回执 ID', copied: '已复制回执 ID。', exportReceipt: '导出回执 JSON',
      local_retracted: '本地已撤回', upstream_pending: '等待 QuoteMem 处理',
      upstream_confirmed: 'QuoteMem 已确认', upstream_unavailable: 'QuoteMem 已无法提供',
      upstream_skipped: '已跳过上游操作', upstream_failed: '上游等待重试',
      upstream_needs_review: '上游需要人工核对', retryAt: '可重试时间',
      quotemem_revision_changed: 'QuoteMem 的记忆版本已变化。',
      missing_quotemem_token: '服务需要配置 QuoteMem 凭据。',
      quotemem_authorization_failed: 'QuoteMem 拒绝了请求。',
      quotemem_unavailable: 'QuoteMem 暂时不可用。',
      quotemem_rejected_request: 'QuoteMem 拒绝了该操作。',
      quotemem_forget_prepare_unavailable: 'QuoteMem 未返回确认请求。',
      quotemem_forget_not_verified: 'QuoteMem 未核验该操作。',
      invalid_quotemem_url: '服务配置的 QuoteMem 地址无效。',
    };
    const panelStyle = { color: 'var(--dsw-alias-text-l1)', width: '100%', maxHeight: '18rem', overflowY: 'auto' };
    const rowStyle = { borderTop: '1px solid var(--dsw-alias-border-l1)', padding: '0.45rem 0' };

    return {
      inject: ['slots', 'remote', 'remote.commands', 'locale'],
      apply(ctx) {
        ctx.effect(() => ctx.locale.register(namespace, { en, zh }), 'QuoteMem-team panel locale');
        const t = ctx.locale.bind(namespace);

        async function operation(sessionId, command) {
          const reply = await ctx.remote.commands.execute(sessionId, command, []);
          if (!reply.ok) throw new Error(reply.error.message);
          const result = reply.value?.result;
          if (result?.kind !== 'success') throw new Error(result?.text || t('unavailable'));
          return JSON.parse(result.text);
        }

        const cardStyle = { color: 'var(--dsw-alias-text-l1, inherit)', fontSize: '13px', lineHeight: 1.55,
          border: '1px solid #8896a74a', borderRadius: 12, padding: '10px 14px', marginBlock: 6,
          maxHeight: 'min(44vh, 26rem)', overflow: 'auto', overflowWrap: 'anywhere' };
        const flex = { display: 'flex', alignItems: 'center', flexWrap: 'wrap', gap: 8 };
        const noteStyle = { whiteSpace: 'pre-wrap', margin: '6px 0', padding: '7px 10px',
          background: '#8495ad12', borderRadius: 6 };
        function Suggestion({ card, sessionId, later, done, pin }) {
          const [draft, setDraft] = React.useState(null);
          const [editing, setEditing] = React.useState(false);
          const [record, setRecord] = React.useState('');
          const [busy, setBusy] = React.useState(false);
          const [error, setError] = React.useState('');
          const local = ['sensitive', 'uncertain'].includes(card.kind);
          const notice = ['shared', 'offline', 'changed'].includes(card.kind);
          const edited = draft && record !== draft.record;
          const perform = async (action, value) => {
            if (busy) return;
            setBusy(true);
            setError('');
            try {
              const result = await operation(sessionId, '/team-card ' + JSON.stringify({ id: card.id, action, record: value }));
              if (action === 'preview') {
                if (local) {
                  result.record = t('template').split('\n').map((line, i) => line + (result.fields?.[i] || '')).join('\n');
                  setEditing(true);
                }
                setDraft(result);
                setRecord(result.record);
                return;
              }
              if (result.pending) { setError(t('stillPending')); return; }
              done(action === 'private' ? t('myDevice') + ' ' + result.path : action === 'hide' ? '' :
                t(({ withdraw: 'removed', dismiss: 'skipped', submit: 'sent',
                  confirm: card.kind === 'decision' ? 'approved' : 'sharedFix' })[action]));
            } catch (cause) {
              setError(t(['invalid', 'stale'].includes(cause.message) ? cause.message : 'unavailable'));
            } finally { setBusy(false); }
          };
          function button(label, handler, primary = false) {
            return h('button', { type: 'button', disabled: busy, onClick: handler,
              style: { cursor: busy ? 'wait' : 'pointer', color: primary ? 'white' : 'inherit', fontSize: 12,
                borderRadius: 7, padding: '4px 10px', background: primary ? '#245ed0' : 'transparent',
                border: primary ? '1px solid #245ed0' : '1px solid #8896a752' } }, t(label));
          }
          const open = () => { pin(card.id); return perform('preview'); };
          return h('section', { style: cardStyle, 'aria-label': t('queue'), 'data-quotemem-card': card.kind },
            h('div', { style: flex, role: 'status' },
              h('span', { style: { width: 8, height: 8, borderRadius: '50%', background:
                card.kind === 'shared' ? '#14956f' : (card.kind === 'sensitive' || card.kind === 'conflict') ? '#d97706' : '#3975e4' } }),
              h('strong', null, t(card.kind)), h('small', { style: { opacity: .72 } }, 'QuoteMem · ', card.room),
              notice && card.kind === 'shared' && button('withdraw', () => perform('withdraw')),
              notice && button('skip', () => perform('hide'))),
            !notice && h('div', { style: { margin: '4px 0 8px', opacity: .8 } },
              t(local ? card.kind === 'sensitive' ? 'safeNote' : 'incomplete' : 'pendingNote')),
            draft?.previous && h('div', null, h('small', null, t('currentFix')), h('p', { style: noteStyle }, draft.previous)),
            draft && !editing && h('div', null, draft.previous && h('small', null, t('draftFix')),
              h('p', { style: noteStyle }, record)),
            editing && h('textarea', { rows: 4, value: record, maxLength: 600, disabled: busy,
              'aria-label': t('edit'), style: { ...noteStyle, width: '100%', boxSizing: 'border-box', color: 'inherit' },
              onKeyDown: e => e.stopPropagation(), onChange: e => setRecord(e.target.value) }),
            draft?.review_only && h('p', null, t(card.kind === 'decision' ? 'readOnlyDecision' : 'readOnlyFix')),
            draft && h('small', null, t('location')),
            !notice && h('div', { style: { ...flex, marginTop: 6 } },
              !draft && button(card.kind === 'sensitive' ? 'redacted' : local ? 'edit' : 'openCard', open, true),
              editing && button('checkText', () => setEditing(false), true),
              draft && !editing && !draft.review_only && (local ?
                button('submit', () => perform('submit', record), true) :
                button(edited ? 'edited' : 'approveDraft', () => perform('confirm', edited ? record : undefined), true)),
              draft && !editing && card.kind !== 'decision' && button('edit', () => setEditing(true)),
              draft && !editing && button('private', () => perform('private', record)),
              editing && button('cancel', () => { setEditing(false); setRecord(draft.record); if (local) setDraft(null); }),
              !editing && button('dismissDraft', () => perform(local ? 'hide' : 'dismiss')),
              !editing && !edited && button('later', later)),
            error && h('p', { role: 'alert' }, error, ' ', button('skip', () => perform('hide'))));
        }

        function CardStack({ items, sessionId }) {
          const [snoozed, snooze] = React.useState([]);
          const [message, setMessage] = React.useState('');
          const [pinned, pin] = React.useState('');
          const current = items.find(item => item.id === pinned) || items.find(item => !snoozed.includes(item.id));
          return h('div', null,
            message && h('div', { role: 'status', style: { ...flex, overflowWrap: 'anywhere', fontSize: 12 } }, message,
              h('button', { type: 'button', onClick: () => setMessage('') }, t('skip'))),
            current && h(Suggestion, { key: current.id, card: current, sessionId, pin,
              done: text => { pin(''); setMessage(text); },
              later: () => { pin(''); snooze([...snoozed, current.id]); } }),
            !current && items.length > 0 && h('button', { type: 'button', onClick: () => snooze([]) },
              t('queue'), ' · ', items.length));
        }
        function Notifications({ sessionId, useProjection }) {
          const items = useProjection('quoteMemCards');
          if (!sessionId || !items) return null;
          return h(CardStack, { key: sessionId, items, sessionId });
        }

        ctx.slots.inject('conversation.input.dock', () => ctx.slots.register({
          name: 'conversation.input.dock', id: 'quotemem-team-notifications', order: 20,
        }, Notifications));

        function Panel({ useSession, sessionId: activeId }) {
          const selectedId = useSession(view => view.sessionId ?? view.id);
          const sessionId = activeId ?? selectedId;
          const [items, setItems] = React.useState(null);
          const [receipts, setReceipts] = React.useState({});
          const [error, setError] = React.useState('');
          const [notice, setNotice] = React.useState('');
          const [busy, setBusy] = React.useState(false);
          const [key, setKey] = React.useState('');
          const [handoff, setHandoff] = React.useState(null);
          const [drafts, setDrafts] = React.useState(null);
          const refresh = async () => {
            setHandoff(null);
            setDrafts(null);
            setItems(null);
            const [versions, queue] = await Promise.all([operation(sessionId, '/team-shared'),
              operation(sessionId, '/team-drafts').catch(() => null)]);
            setItems(versions.items);
            if (queue) setDrafts({ ...queue, sessionId });
            else setError(t('draftOutage'));
          };
          async function request(callback) {
            setError('');
            setNotice('');
            setBusy(true);
            try {
              await callback();
            } catch (cause) {
              setError(cause.message || t('unavailable'));
            } finally {
              setBusy(false);
            }
          }
          function action(command, revision) {
            return request(async () => {
              await operation(sessionId, `/${command} ${revision}`);
              await refresh();
            });
          }
          function reviewDraft(row, approve) {
            return request(async () => {
              try {
                const command = approve ? 'team-accept-draft' : 'team-dismiss-draft';
                await operation(sessionId, `/${command} ${row.draft_id}`);
                if (approve) {
                  if (!row.lesson_reason) setKey(row.key);
                  setNotice(t(row.lesson_reason ? 'sharedFix' : 'approved'));
                }
              } finally {
                await refresh();
              }
            });
          }
          function discover(command = '/team-discover') {
            return request(async () => {
              const result = await operation(sessionId, command);
              setNotice(['scanned', 'evaluated', 'drafted'].map(k => t(k) + ' ' + result[k]).join(' · ') +
                (result.has_more ? ' · ' + t('more') : ''));
              await refresh();
            });
          }
          function draftCards() {
            if (drafts?.sessionId !== sessionId || (!drafts?.items?.length && !drafts?.discovery_enabled)) return null;
            return h('section', { style: { overflowWrap: 'anywhere' } },
              h('strong', null, t('drafts'), ' · ', drafts.room_id),
              drafts.discovery_enabled && h('div', null, h('p', null, t('modelNote')), button('discover', () => discover())),
              drafts.change_scan_enabled && h('div', null, h('p', null, t('changeNote')), button('changes', () => discover('/team-changes'))),
              h('p', null, t('reviewOnly')),
              drafts.items.map(row => h('article', { style: rowStyle, key: row.draft_id },
                row.blocked ? h('p', null, t('blockedDraft')) : h('div', null,
                  h('strong', null, row.key),
                  row.discovery_kind && row.discovery_kind !== 'rule' && !row.lesson_reason && h('small', null, ' · ', t('semantic')),
                  row.review_only && ['rule', 'live'].includes(row.discovery_kind) && h('p', { style: { whiteSpace: 'pre-wrap' } },
                    t('readOnlyDecision'), '\n', row.previous),
                  row.previous && (!row.review_only || row.lesson_reason) && h('p', { style: { whiteSpace: 'pre-wrap' } }, t(row.review_only ? 'before' : 'previous'), ' · ', row.previous),
                  row.lesson_reason && row.review_only && h('small', null, t('readOnlyFix')),
                  row.change_status ? h('div', null,
                    h('b', null, t(row.change_status === 'proposed' ? 'proposedChange' : row.change_status)),
                    h('p', null, t('before'), ' · ', row.sources[1].speaker || '', '　', row.before),
                    row.objections?.map(s => h('p', { key: s.revision_id }, t('objected'), ' · ', s.speaker || '', '　', s.quote)),
                    h('p', null, t('after'), ' · ', row.sources[0].speaker || '', '　', row.after),
                    row.review_only ? h('small', null, t('noApproval')) : h('p', { style: { whiteSpace: 'pre-wrap' } }, row.record))
                    : h('p', { style: { whiteSpace: 'pre-wrap' } }, t(row.lesson_reason || 'newDecision'), '\n', row.record),
                  h('details', null, h('summary', null, t('preview'), ' · ', row.sources.length),
                    row.sources.map((source, i) => h('p', { key: i, style: { whiteSpace: 'pre-wrap' } },
                      [source.session_id, source.speaker, source.quote].filter(Boolean).join(' · '))))),
                !row.blocked && !row.review_only && button('approveDraft', () => reviewDraft(row, true)),
                button('dismissDraft', () => reviewDraft(row, false)))));
          }
          function exportReceipt(id) {
            return request(async () => {
              const artifact = await operation(sessionId, `/team-receipt ${id}`);
              const blob = new Blob([JSON.stringify(artifact, null, 2) + '\n'], { type: 'application/json' });
              const url = URL.createObjectURL(blob);
              try {
                const download = document.createElement('a');
                download.href = url;
                download.download = `withdrawal-${id}.json`;
                download.click();
              } finally {
                setTimeout(() => URL.revokeObjectURL(url), 0);
              }
            });
          }
          const button = (label, onClick) => h('button', { type: 'button', disabled: busy, onClick }, t(label));
          function lookup(target) {
            setKey(target);
            setHandoff(null);
            return request(async () => {
              const data = await operation(sessionId, target ? `/team-handoff ${target}` : '/team-handoff');
              setHandoff({ sessionId, data });
            });
          }
          function handoffCard() {
            if (!handoff || handoff.sessionId !== sessionId || (handoff.data.key ?? '') !== key.trim()) return null;
            const { room_id, current, history, support, recent } = handoff.data;
            if (recent?.length) return h('ol', { style: rowStyle }, recent.map(row =>
              h('li', { key: row.key }, h('button', { type: 'button', disabled: busy, onClick: () => lookup(row.key),
                style: { textAlign: 'left', overflowWrap: 'anywhere' } }, row.key, ' · ', row.decision))));
            if (!current) return h('p', { role: 'status' }, t('missing'));
            const roles = current.responsibility;
            return h('article', { style: { ...rowStyle, overflowWrap: 'anywhere' } },
              h('strong', null, room_id, ' · ', current.decision),
              current.transition && h('p', null, t('before'), ' · ', current.transition.previous_speaker || '', '　', current.transition.before,
                ' → ', current.transition.speaker || '', '　', current.transition.after),
              current.transition?.objections?.map(s => h('p', { key: s.revision_id }, t('objected'), ' · ', s.speaker || '', '　', s.statement)),
              current.reason && h('p', null, t('reason'), ' · ', current.reason),
              ['owner', 'reviewer', 'backup', 'announcer'].map(role =>
                (role === 'owner' || roles[role]) && h('div', { key: role }, t(role), ' · ', roles[role] || t('unknown'))),
              h('small', null, t('recorded'), ' · ', current.recorded_by, ' · ', current.evidence.source || current.evidence.id),
              history.length > 0 && h('details', null, h('summary', null, t('past')),
                history.map(row => h('p', { key: row.revision_id }, row.decision, ' · ', row.reason || row.recorded_by))),
              support.length > 0 && h('details', null, h('summary', null, t('support')),
                support.map(row => h('p', { key: row.revision_id }, row.session_id || row.key, ' · ',
                  row.speaker || row.recorded_by, ' · ', row.statement))));
          }
          function withdrawal(receipt) {
            const { receipt_id, stage, reason_code, retry_at_ms } = receipt;
            const reasonKey = Object.hasOwn(en, reason_code) && reason_code;
            return h('div', { role: 'status' }, t('receipt'), ' ', h('code', null, receipt_id), ' · ', t(stage),
              reasonKey && h('p', null, t(reasonKey)),
              retry_at_ms != null && h('p', null, t('retryAt'), ' ', new Date(retry_at_ms).toLocaleString()),
              navigator.clipboard?.writeText && button('copyReceipt', () => request(async () => {
                await navigator.clipboard.writeText(receipt_id);
                setNotice(t('copied'));
              })),
              button('exportReceipt', () => exportReceipt(receipt_id)));
          }
          return h('details', {
            style: panelStyle, 'data-quotemem-team-panel': '',
            onToggle: event => { if (event.currentTarget.open) void request(refresh); },
          }, h('summary', null, t('title')),
          h('div', { style: { display: 'flex', gap: '0.4rem', alignItems: 'center', flexWrap: 'wrap' } },
            h('strong', null, t('handoff')),
            h('input', { value: key, placeholder: t('key'), 'aria-label': t('key'), maxLength: 120, disabled: busy,
              onChange: event => { setKey(event.target.value); setHandoff(null); },
              onKeyDown: event => {
                event.stopPropagation();
                if (event.key === 'Enter' && !event.isComposing) { event.preventDefault(); void lookup(key.trim()); }
              } }),
            button('recent', () => lookup('')),
            key.trim() && button('lookup', () => lookup(key.trim()))),
          handoffCard(),
          button('refresh', () => request(refresh)),
          error && h('div', { role: 'status' }, error),
          notice && h('div', { role: 'status' }, notice),
          draftCards(),
          items?.length === 0 && !drafts?.items?.length && h('p', null, t('empty')),
          items?.map(item => h('article', { style: rowStyle, key: item.revision_id },
            h('strong', null, item.key), ' · ', item.scope, ' · ', t(item.state),
            item.assertion && h('p', { style: { margin: '0.25rem 0', whiteSpace: 'pre-wrap' } }, item.assertion),
            h('div', { style: { display: 'flex', gap: '0.35rem', flexWrap: 'wrap' } },
              button('readers', () => request(async () => {
                const data = await operation(sessionId, `/team-readers ${item.revision_id}`);
                setReceipts(current => ({ ...current, [item.revision_id]: data.items }));
              })),
              item.state === 'proposed' && button('confirm', () => action('team-confirm', item.revision_id)),
              ['proposed', 'confirmed'].includes(item.state) && button('withdraw', () => action('team-withdraw', item.revision_id))),
            item.withdrawal_receipt && withdrawal(item.withdrawal_receipt),
            receipts[item.revision_id] && (receipts[item.revision_id].length ? h('ul', null,
              receipts[item.revision_id].map(row => h('li', { key: row.principal },
                row.principal, ' · ', new Date(row.delivered_at * 1000).toLocaleString()))) : h('p', null, t('nobody'))))));
        }

        ctx.slots.inject('conversation.composer.dock', () => ctx.slots.register({
          name: 'conversation.composer.dock', id: 'quotemem-team-shared-memory', order: 20,
        }, Panel));
      },
    };
  },
});
