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
      unavailable: 'Shared memory could not be loaded.', receipt: 'Withdrawal receipt', receiptStatus: 'Receipt status',
    };
    const zh = {
      title: '共享记忆', refresh: '刷新', readers: '已提供给', confirm: '确认', withdraw: '撤回',
      empty: '暂无已提交的共享版本。', nobody: '暂未向其他成员提供。',
      proposed: '待确认', confirmed: '已确认', withdrawn: '已撤回', superseded: '已替换',
      unavailable: '无法读取共享记忆。', receipt: '撤回回执', receiptStatus: '查看回执状态',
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
          const [withdrawals, setWithdrawals] = React.useState({});
          const [error, setError] = React.useState('');
          const [busy, setBusy] = React.useState(false);
          const refresh = async () => setItems((await operation(sessionId, '/team-shared')).items);
          async function request(callback) {
            setError('');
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
              const result = await operation(sessionId, `/${command} ${revision}`);
              if (result.receipt_id) setWithdrawals(current => ({ ...current, [revision]: result }));
              await refresh();
            });
          }
          const button = (label, onClick) => h('button', { type: 'button', disabled: busy, onClick }, t(label));
          return h('details', {
            style: panelStyle, 'data-quotemem-team-panel': '',
            onToggle: event => { if (event.currentTarget.open) void request(refresh); },
          }, h('summary', null, t('title')),
          button('refresh', () => request(refresh)),
          error && h('div', { role: 'status' }, error),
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
            withdrawals[item.revision_id] && h('div', { role: 'status' },
              t('receipt'), ' ', withdrawals[item.revision_id].receipt_id, ' · ', withdrawals[item.revision_id].stage, ' ',
              button('receiptStatus', () => request(async () => {
                const result = await operation(sessionId, `/team-receipt ${withdrawals[item.revision_id].receipt_id}`);
                setWithdrawals(current => ({ ...current, [item.revision_id]: result }));
              }))),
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
