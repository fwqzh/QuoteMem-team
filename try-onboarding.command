#!/bin/sh
# Self-contained two-person walkthrough using the installed DSH, no paid model.
set -eu
cd "$(dirname "$0")"
export PATH="/opt/homebrew/bin:/usr/local/bin:/opt/anaconda3/bin:$PATH"
if command -v uv >/dev/null 2>&1; then
  UV_CACHE_DIR=$(uv cache dir)
  export UV_CACHE_DIR
fi
python3 -u - <<'PY'
import json
import os
from pathlib import Path
import socket
import subprocess
import tempfile
from urllib.request import Request, urlopen

with tempfile.TemporaryDirectory() as folder:
    root = Path(folder).resolve()
    env = dict(os.environ, HOME=str(root), DSH_HOME=str(root / 'isolated'), DSH_AGENTS_HOME=str(root / 'agents'),
               DSH_TELEMETRY_DISABLED='1', UV_QUIET='1')
    with socket.socket() as s:
        s.bind(('127.0.0.1', 0))
        port = str(s.getsockname()[1])

    def host(action, *args):
        return json.loads(subprocess.check_output(['./team-host', action, 'Demo', *args], env=env, text=True))

    print('本机邀请演示 · 只监听回环地址，使用临时 DSH 配置和团队数据库')
    print('正在准备服务，首次运行需要安装依赖…')
    team = host('host', '--uses', '2', '--port', port)
    try:
        print('① 团队已启动，已签发限用两次的邀请。')
        def join(name):
            info = json.loads(subprocess.check_output(['./team-connect', '--name', name], env=env,
                                                       input=team['url'], text=True))
            profile = Path(info['launch']).parent
            print('②', name, '已加入，身份和房间读取通过。')
            return json.loads((profile / 'dsh/quotemem-connection.json').read_text())

        alice, bob = join('alice'), join('bob')
        def post(config, route, data):
            req = Request(config['TEAM_URL'] + '/v1/workspaces/Demo/' + route,
                          data=json.dumps(data).encode(), headers={'Authorization': 'Bearer ' + config['TEAM_TOKEN'],
                                                                 'Content-Type': 'application/json'})
            with urlopen(req, timeout=10) as response:
                return json.load(response)

        room = {'room_id': 'team'}
        draft = post(alice, 'handoffs/capture', dict(room, natural=True, text='缓存统一用 Caffeine'))
        assert not post(bob, 'handoffs/read', room)['recent']
        print('③ Alice 提出缓存方案，确认前 Bob 看不到。')
        result = post(alice, 'handoffs/drafts/' + draft['draft_id'] + '/confirm', room)
        print('④ 模拟 Alice 确认，Bob 读到', post(bob, 'handoffs/read', room)['recent'][0]['decision'])
        post(alice, 'memories/' + result['revision_id'] + '/withdraw', {})
        assert not post(bob, 'handoffs/read', room)['recent']
        print('⑤ Alice 撤回后，Bob 再次查询已看不到这条决定。')
    finally:
        host('host-stop')
print('演示完成。已停止临时服务，清除演示数据。')
PY
if [ -t 0 ]; then
  printf '按回车退出。'
  read -r reply
fi
