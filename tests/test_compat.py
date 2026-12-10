import unittest
from contextlib import ExitStack, closing
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from http.server import ThreadingHTTPServer

import httpx
from quotemem.adapters.http.models import AddResponseV1, SearchResponseV1

from quotemem_team import rooms
from quotemem_team.__main__ import handler
from quotemem_team.store import Store


class CompatHTTPTest(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.store = self.stack.enter_context(closing(Store(Path(self.stack.enter_context(TemporaryDirectory())))))
        self.token = self.store.member("lab", "alice", "admin")
        self.other = self.store.member("lab", "bob", "member")
        with self.store.transaction(write=True) as db:
            self.admin = self.store.authenticate(db, "lab", "Bearer " + self.token)
            rooms.create(db, self.admin, {"room_id": "ops"})
        server = ThreadingHTTPServer(("127.0.0.1", 0), handler(self.store, compat_workspace="lab"))
        Thread(target=server.serve_forever, daemon=True).start()
        self.stack.callback(server.server_close)
        self.stack.callback(server.shutdown)
        self.http = self.stack.enter_context(httpx.Client(base_url=f"http://127.0.0.1:{server.server_port}"))
        self.body = {"source_metadata_version": 1, "user_id": "ops", "session_id": "handoff", "request_id": "r1",
                     "messages": [{"role": "user", "speaker": "Li", "content": "Mina owns the rollout."}]}

    def post(self, route, body, token=None):
        return self.http.post(route, json=body, headers={"Authorization": "Bearer " + (token or self.token)})

    def test_upstream_wire_and_idempotent_publication(self):
        r = self.post("/add", self.body)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(AddResponseV1.from_body(r.content).outcome.added, 1)
        self.assertEqual(self.post("/add", self.body).json(), r.json())
        changed = dict(self.body, messages=[{"role": "user", "content": "Changed."}])
        self.assertEqual(self.post("/add", changed).status_code, 409)
        result = self.post("/search", {"user_id": "ops", "query": "rollout owner", "top_k": 10})
        hit, = SearchResponseV1.from_body(result.content).data
        self.assertIn("Mina owns the rollout.", hit.content)
        self.assertIn("Li", hit.content)
        with self.store.transaction() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM versions").fetchone()[0], 1)

    def test_scope_and_replay_are_authorized(self):
        self.assertEqual(self.post("/add", self.body).status_code, 200)
        for route, form in (("/add", self.body), ("/search", {"query": "rollout", "user_id": "ops"})):
            self.assertEqual(self.post(route, form, "bogus").status_code, 401)
            self.assertEqual(self.post(route, form, self.other).status_code, 404)
        with self.store.transaction(write=True) as db:
            rooms.set_member(db, self.admin, "ops", "bob", "member")
        self.assertTrue(self.post("/search", {"query": "rollout", "user_id": "ops"}, self.other).json()["data"])

    def test_batch_is_atomic_and_unsupported_search_filters_are_rejected(self):
        invalid = dict(self.body, messages=self.body["messages"] + [{"role": "user", "content": "x"*4001}])
        self.assertEqual(self.post("/add", invalid).status_code, 422)
        self.assertEqual(self.post("/search", {"user_id": "ops", "query": "rollout"}).json(), {"data": []})
        self.assertEqual(self.post("/search", {"user_id": "ops", "query": "rollout", "options": ["Mina"]}).status_code, 422)

    def test_governed_room_requires_normal_intake(self):
        with self.store.transaction(write=True) as db:
            rooms.create(db, self.admin, {"room_id": "payments", "position": {
                "purpose": "Payment incident handoff", "categories": ["cause"]}})
        r = self.post("/add", dict(self.body, user_id="payments"))
        self.assertEqual((r.status_code, r.json()["error"]), (409, "room_intake_required"))
