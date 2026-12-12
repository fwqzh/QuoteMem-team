"""Enrollment limits and a real three-profile DSH handoff on a temporary TLS host."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from http.server import ThreadingHTTPServer
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

from quotemem_team import invitations, lan, onboarding, rooms
from quotemem_team.client import WorkspaceClient
from quotemem_team.store import Problem, Store
from test_dsh_live import ScriptedDshModel, result_content

ROOT = Path(__file__).resolve().parents[1]


class InviteTest(unittest.TestCase):
    def setUp(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.store = self.enterContext(closing(Store(folder / 'team')))
        onboarding.initialize(self.store, 'company', 'launch', True)

    def issue(self, uses=1, hours=24):
        with self.store.transaction(write=True) as db:
            actor = self.store.local_actor(db, 'company', 'operator')
            info = invitations.issue(db, actor, 'launch', uses=uses, hours=hours)
        return dict(id=info['id'], secret=info['secret'], principal='alice', device_key=secrets.token_urlsafe())

    def accept(self, body):
        try:
            with self.store.transaction(write=True) as db:
                return invitations.accept(db, 'company', body)['principal']
        except Problem as error:
            return error.code

    def test_single_use_retry_and_scope(self):
        body = self.issue()
        with self.store.transaction() as db:
            view = invitations.preview(db, '/join/company/' + body['id'])
            self.assertTrue(view['available'])
            self.assertNotIn(body['secret'], json.dumps(view))
        self.assertEqual(self.accept(dict(body, secret=secrets.token_urlsafe())), 'invalid_invite')
        self.assertEqual(self.accept(dict(body, principal='operator')), 'choose_another_name')
        self.assertEqual(self.accept(dict(body, role='admin')), 'invalid_enrollment')
        self.assertEqual(self.accept(body), 'alice')
        self.assertEqual(self.accept(body), 'alice')
        self.assertEqual(self.accept(dict(body, device_key=secrets.token_urlsafe())), 'invite_closed')
        authorization = 'Bearer ' + body['device_key']
        with self.store.transaction() as db:
            actor = self.store.authenticate(db, 'company', authorization)
            self.assertEqual((actor['role'], actor['credential_kind']), ('member', 'agent'))
            self.assertEqual([r['room_id'] for r in rooms.list_rooms(db, actor)['items']], ['launch'])
        self.store.revoke_member('company', 'alice')
        self.accept(body)
        with self.store.transaction() as db, self.assertRaises(Problem):
            self.store.authenticate(db, 'company', authorization)

    def test_capacity_race(self):
        body = self.issue()
        applicants = [dict(body, principal=n, device_key=secrets.token_urlsafe()) for n in ('bob', 'alice')]
        with ThreadPoolExecutor(2) as pool:
            results = list(pool.map(self.accept, applicants))
        self.assertEqual(results.count('invite_closed'), 1)
        self.assertEqual(len({'bob', 'alice'}.intersection(results)), 1)

    def test_expiry_revocation_and_issuer(self):
        body = self.issue(0, 1)
        with patch('quotemem_team.invitations.time.time', return_value=2**42):
            self.assertEqual(self.accept(body), 'invite_closed')
        permanent = self.issue(0, 0)
        self.assertEqual(self.accept(permanent), 'alice')
        onboarding.revoke(self.store, 'company', permanent['id'])
        self.assertEqual(self.accept(dict(permanent, principal='bob')), 'invite_closed')
        self.store.revoke_member('company', 'operator')
        self.assertEqual(self.accept(body), 'invalid_invite')

    def test_invalid_hosts(self):
        for ip in ['0.0.0.0', '8.8.8.8', '224.0.0.1']:
            with self.assertRaises(ValueError):
                lan.address(ip)
        for url in ['http://team.example.org', 'https://user@host', 'https://host?x=1', 'https://host/a']:
            with self.assertRaises(ValueError):
                onboarding.public_origin(url)


@unittest.skipUnless(os.environ.get('DSH_BIN') and os.name == 'posix', 'requires DSH CLI')
class ThreeMembersTest(unittest.TestCase):
    def test_tls_team(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        with socket.socket() as sock:
            sock.bind(('127.0.0.1', 0))
            port = sock.getsockname()[1]
        host = folder / 'service'
        env = dict(PATH=str(Path(os.environ['DSH_BIN']).parent) + os.pathsep + os.environ['PATH'],
                   DSH_HOME=str(folder / 'personal'), DSH_AGENTS_HOME=str(folder / 'personal-agents'),
                   DSH_TELEMETRY_DISABLED='1')
        cmd = [sys.executable, '-B', '-m', 'quotemem_team', '--data-dir', str(host)]

        def manage(*args):
            return json.loads(subprocess.check_output([*cmd, *args], cwd=ROOT, timeout=40, text=True))

        result = manage('host', 'Backend', '--uses', '3', '--port', str(port), '--lan', '127.0.0.1')
        self.addCleanup(manage, 'host-stop', 'Backend')
        self.assertEqual(result['reachability'], 'lan_https')
        link = result['url']
        client = ROOT / 'quotemem_team/connect.mjs'
        profiles = folder / 'my clients'

        def connect(name, url=link, error=None):
            outcome = subprocess.run(['node', client, '--name', name, '--home', profiles, '--share-fixes'],
                                     cwd=folder, env=env, input=url, text=True, capture_output=True, timeout=80)
            self.assertNotIn(link.partition('#')[2], outcome.stdout + outcome.stderr)
            if error:
                self.assertNotEqual(outcome.returncode, 0)
                self.assertIn(error, outcome.stderr)
                return
            self.assertEqual(outcome.returncode, 0, outcome.stderr)
            return json.loads(outcome.stdout)

        connect('eve', link.replace('https:', 'http:'), 'Invalid LAN certificate')
        members = {name: Path(connect(name)['launch']) for name in ('alice', 'bob', 'carol')}
        self.assertEqual(connect('bob')['status'], 'already_connected')
        connect('eve', error='invite_closed')
        self.assertEqual(len(list(profiles.glob('.profile-*'))), 3)
        self.assertFalse((folder / 'personal').exists())
        configs = {n: json.loads((p.parent / 'dsh/quotemem-connection.json').read_text()) for n, p in members.items()}
        self.assertEqual(len({c['TEAM_TOKEN'] for c in configs.values()}), 3)
        self.assertTrue(all(c['TEAM_AUTO_LESSONS'] == '1' for c in configs.values()))

        model = self.enterContext(ThreadingHTTPServer(('127.0.0.1', 0), ScriptedDshModel))
        worker = threading.Thread(target=model.serve_forever, args=(.02,), daemon=True)
        worker.start()
        self.addCleanup(worker.join)
        self.addCleanup(model.shutdown)
        model.tool_prefix = ''
        model.requests = []
        env.update(DEEPSEEK_API_KEY='fixture-key', DEEPSEEK_BASE_URL=f'http://127.0.0.1:{model.server_port}')

        def tool(member, name='memory_handoff', **args):
            model.plan = ((name, args),)
            outcome = subprocess.run([members[member], '--profile', 'headless', '--json', 'Check team handoff.'],
                                     cwd=folder, env=env, capture_output=True, text=True, timeout=45)
            self.assertEqual(outcome.returncode, 0, outcome.stderr[-450:])
            self.assertNotIn(configs[member]['TEAM_TOKEN'], json.dumps(model.requests))
            events = [json.loads(line) for line in outcome.stdout.splitlines()]
            return next(result_content({'content': e['result']}) for e in events if e['type'] == 'tool_result')

        proposal = tool('alice', 'memory_handoff_propose', key='release', source='minutes',
                        record='决定：网关周五发布', allow_declared=True, operation_id='join-test')
        self.assertEqual(proposal['state'], 'proposed')
        ref = proposal['revision_id']
        self.assertFalse(tool('bob')['recent'])
        config = configs['alice']
        alice = WorkspaceClient(config['TEAM_URL'], 'Backend', config['TEAM_TOKEN'], host / 'lan.pem')
        alice.post(f'memories/{ref}/confirm', {})
        self.assertEqual(tool('bob')['recent'][0]['key'], 'release')
        self.assertEqual(manage('host-stop', 'Backend')['status'], 'stopped')
        manage('host', 'Backend')
        self.assertEqual(tool('carol')['recent'][0]['key'], 'release')
        alice.post(f'memories/{ref}/withdraw', {})
        self.assertFalse(tool('carol')['recent'])
        self.assertFalse((folder / 'personal').exists())
