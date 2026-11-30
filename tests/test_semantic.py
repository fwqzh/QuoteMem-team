"""Exercise hybrid context selection and withdrawal through the workspace API."""

import unittest
from urllib.error import HTTPError

from quotemem.providers.adapters import ProviderError

from quotemem_team import semantic
from quotemem_team.__main__ import handler
from quotemem_team.client import WorkspaceClient
from test_intake import RoomIntakeFixture


class SemanticRoomTest(RoomIntakeFixture, unittest.TestCase):
    def test_semantic_recall_uses_current_visible_heads_and_survives_provider_loss(self):
        room = self.lead.post("rooms", {"room_id": "semantic"})["room_id"]
        for user in ("alice", "bob"):
            self.lead.post(f"rooms/{room}/members", {"principal": user, "role": "member"})
        self.lead.post("rooms", {"room_id": "other"})
        self.lead.post("rooms/other/members", {"principal": "alice", "role": "member"})
        query = "What vehicle moves parcels?"
        record = "Deliveries use cargo bicycles."
        private = "Private cargo records."
        indexed = []
        queries = []
        failing = False

        def embed(texts, *, query=False):
            (queries if query else indexed).extend(texts)
            if failing:
                raise ProviderError("unavailable")
            return [semantic.VECTOR.pack(1.0, *([0.0] * 1023)) for _ in texts]

        def publish(assertion, scope, key):
            source = self.evidence(assertion, scope)
            memory = self.human.post("memories", {"scope": scope, "key": key, "assertion": assertion,
                                     "evidence_id": source, "allow_declared": True})
            self.human.post(f"memories/{memory['revision_id']}/confirm", {})
            return source, memory["revision_id"]

        source, revision = publish(record, f"room:{room}", "delivery")
        publish(private, "private", "personal")
        publish("Other Room cargo records.", "room:other", "other")
        self.assertEqual(semantic.index_room(self.store, "project", room, embed),
                         {"eligible": 1, "indexed": 1, "added": 1})
        self.assertEqual(semantic.index_room(self.store, "project", room, embed)["added"], 0)
        self.assertEqual(indexed, [record])

        server = self.start_server(handler(self.store, embed=embed))
        endpoint = f"http://127.0.0.1:{server.server_port}"
        reader = WorkspaceClient(endpoint, "project", self.dsh.token)
        selector = {"query": query, "room_id": room, "shared_only": True}
        self.assertEqual(self.dsh.post("contexts", selector)["items"], [])
        view = reader.post("contexts", selector)
        self.assertEqual(view["retrieval_mode"], "hybrid")
        self.assertEqual([item["revision_id"] for item in view["items"]], [revision])
        with self.assertRaises(HTTPError) as forbidden:
            reader.post("contexts", {**selector, "room_id": "other"})
        self.assertEqual(forbidden.exception.code, 404)
        self.assertEqual(queries, [query])

        failing = True
        fallback = reader.post("contexts", {**selector, "query": "cargo bicycles"})
        self.assertNotIn("retrieval_mode", fallback)
        self.assertEqual([item["revision_id"] for item in fallback["items"]], [revision])
        self.human.post(f"evidence/{source}/withdraw", {})
        delta = reader.post(f"contexts/{view['context_id']}/refresh", {"generation": 1})
        self.assertEqual(delta["remove"], [revision])
        self.assertEqual(delta["order"], [])
        self.assertEqual(queries, [query, "cargo bicycles"])
        with self.store.transaction() as db:
            self.assertIsNone(db.execute("SELECT 1 FROM room_memory_vectors WHERE revision_id=?", (revision,)).fetchone())
