window.__ModuleLoader__.load({
  id: '@local/quotemem-team-native',
  factory(require) {
    const React = require('react');
    const h = React.createElement;
    const namespace = 'quotemem-team-native';
    const en = {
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

        function Panel({ useSession }) {
          const sessionId = useSession(view => view.sessionId ?? view.id);
          const [items, setItems] = React.useState(null);
          const [receipts, setReceipts] = React.useState({});
          const [error, setError] = React.useState('');
          const [notice, setNotice] = React.useState('');
          const [busy, setBusy] = React.useState(false);
          const refresh = async () => setItems((await operation(sessionId, '/team-shared')).items);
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
          button('refresh', () => request(refresh)),
          error && h('div', { role: 'status' }, error),
          notice && h('div', { role: 'status' }, notice),
          items?.length === 0 && h('p', null, t('empty')),
          items?.map(item => h('article', { style: rowStyle, key: item.revision_id },
            h('strong', null, item.key), ' · ', item.scope, ' · ', t(item.state),
            item.assertion && h('p', { style: { margin: '0.25rem 0' } }, item.assertion),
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
