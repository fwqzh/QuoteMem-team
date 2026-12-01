"""Exercise hybrid context selection and withdrawal through the workspace API."""

import json
import unittest
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Event
from unittest.mock import patch
from urllib.error import HTTPError

import httpx
from quotemem.providers.adapters import ProviderError

from quotemem_team import semantic
from quotemem_team.__main__ import handler
from quotemem_team.client import WorkspaceClient
from quotemem_team.store import Store
from test_intake import RoomIntakeFixture


class SemanticRoomTest(RoomIntakeFixture, unittest.TestCase):
    def test_index_rechecks_withdrawal_after_parallel_provider_requests(self):
        room = self.lead.post("rooms", {"room_id": "semantic"})["room_id"]
        sources = []
        with self.store.transaction(write=True) as db:
            author = self.store.authenticate(db, "project", f"Bearer {self.lead.token}")
            for index in range(21):
                value = f"Record {index}"
                evidence = self.store.evidence(db, author, {"scope": f"room:{room}", "quote": value, "source": value})
                sources.append(evidence["evidence_id"])
                self.store.publish(db, author, {"scope": f"room:{room}", "key": value, "assertion": value,
                                                **evidence})

        pending = Barrier(3)
        finish = Event()

        def embed(texts):
            pending.wait(timeout=10)
            if not finish.wait(10):
                raise TimeoutError("Test withdrawal is still pending")
            return [semantic.VECTOR.pack(*([1 / 32] * 1024))] * len(texts)

        with ThreadPoolExecutor(max_workers=1) as worker:
            indexed = worker.submit(semantic.index_room, self.store, "project", room, embed)
            try:
                pending.wait(timeout=10)
                self.lead.post(f"evidence/{sources[0]}/withdraw", {})
            finally:
                finish.set()
            self.assertEqual(indexed.result(timeout=10), {"eligible": 20, "indexed": 20, "added": 20})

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

        def embed(texts, *, query=False, space=None):
            (queries if query else indexed).extend(texts)
            if space is not None:
                self.assertEqual(space, semantic.COMPATIBLE)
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
        with patch.object(Store, "select", side_effect=AssertionError("unchanged hybrid context ranked again")):
            self.assertEqual(reader.post(f"contexts/{view['context_id']}/validate", {"generation": 1})["status"], "valid")
            unchanged = reader.post(f"contexts/{view['context_id']}/refresh", {"generation": 1})
            self.assertEqual((unchanged["generation"], unchanged["order"], unchanged["upsert"]), (1, [revision], []))
        with self.assertRaises(HTTPError) as forbidden:
            reader.post("contexts", {**selector, "room_id": "other"})
        self.assertEqual(forbidden.exception.code, 404)
        self.assertEqual(queries, [query])

        failing = True
        fallback = reader.post("contexts", {**selector, "query": "cargo bicycles"})
        self.assertNotIn("retrieval_mode", fallback)
        self.assertEqual([item["revision_id"] for item in fallback["items"]], [revision])
        failing = False
        embed.space = semantic.ASYMMETRIC
        legacy = reader.post("contexts", selector)
        self.assertEqual([item["revision_id"] for item in legacy["items"]], [revision])
        self.assertEqual(semantic.index_room(self.store, "project", room, embed)["added"], 1)
        self.assertEqual(semantic.index_room(self.store, "project", room, embed)["added"], 0)
        obsolete = reader.post(f"contexts/{view['context_id']}/refresh", {"generation": 1})
        self.assertEqual(obsolete["order"], [])
        view = reader.post("contexts", selector)
        self.assertEqual(view["retrieval_mode"], "hybrid")
        self.assertEqual([item["revision_id"] for item in view["items"]], [revision])
        self.human.post(f"evidence/{source}/withdraw", {})
        delta = reader.post(f"contexts/{view['context_id']}/refresh", {"generation": 1})
        self.assertEqual(delta["remove"], [revision])
        self.assertEqual(delta["order"], [])
        self.assertEqual(queries, [query, "cargo bicycles", query, query])
        with self.store.transaction() as db:
            self.assertIsNone(db.execute("SELECT 1 FROM room_memory_vectors WHERE revision_id=?", (revision,)).fetchone())

    def test_index_changes_revalidate_hybrid_contexts_and_leave_keyword_views_reusable(self):
        room = self.lead.post("rooms", {"room_id": "semantic"})["room_id"]
        self.lead.post(f"rooms/{room}/members", {"principal": "bob", "role": "member"})
        query = semantic.VECTOR.pack(1.0, 0.0, *([0.0] * 1022))
        orthogonal = semantic.VECTOR.pack(0.0, 1.0, *([0.0] * 1022))
        with self.store.transaction(write=True) as db:
            author = self.store.authenticate(db, "project", f"Bearer {self.lead.token}")
            reader = self.store.authenticate(db, "project", f"Bearer {self.dsh.token}")
            revisions = []
            for key, assertion in (("first", "Bicycles carry parcels."), ("second", "Drones carry groceries.")):
                evidence = self.store.evidence(db, author, {"scope": f"room:{room}", "quote": assertion,
                                                           "source": "test", "evidence_mode": "quote"})
                memory = self.store.publish(db, author, {"scope": f"room:{room}", "key": key, "assertion": assertion,
                                                        "evidence_id": evidence["evidence_id"]})
                revisions.append(memory["revision_id"])
            first, second = revisions
            db.execute("INSERT INTO room_memory_vectors(revision_id,workspace,room_id,vector) VALUES (?,?,?,?)",
                       (first, "project", room, orthogonal))
            selector = {"room_id": room, "query": "transport", "max_items": 1}
            hybrid = self.store.build(db, reader, selector, semantic_query=semantic.Query(query))["context_id"]
            keyword = self.store.build(db, reader, {**selector, "query": "bicycles"})["context_id"]
        self.assertEqual(semantic.index_room(self.store, "project", room, lambda texts: [query] * len(texts))["added"], 1)

        def validate(ref, generation):
            return self.dsh.post(f"contexts/{ref}/validate", {"generation": generation})["status"]

        def refresh(generation):
            return self.dsh.post(f"contexts/{hybrid}/refresh", {"generation": generation})

        with patch.object(Store, "select", side_effect=AssertionError("vector update affected keyword recall")):
            self.assertEqual(validate(keyword, 1), "valid")
        self.assertEqual(validate(hybrid, 1), "refresh_required")
        result = refresh(1)
        self.assertEqual((result["remove"], result["order"], result["generation"]), ([first], [second], 2))

        with self.store.transaction(write=True) as db:
            db.execute("UPDATE room_memory_vectors SET vector=? WHERE revision_id=?", (orthogonal, second))
        self.assertEqual(validate(hybrid, 2), "refresh_required")
        self.assertEqual(refresh(2)["order"], [first])
        with self.store.transaction(write=True) as db:
            db.execute("DELETE FROM room_memory_vectors WHERE revision_id=?", (first,))
        self.assertEqual(validate(hybrid, 3), "refresh_required")
        self.assertEqual(refresh(3)["order"], [second])


class ModelStudioVectorsTest(unittest.TestCase):
    def test_native_endpoint_uses_distinct_query_and_document_inputs(self):
        sent = []

        def provider(request):
            self.assertEqual(request.url.host, "dashscope.aliyuncs.com")
            body = json.loads(request.content)
            sent.append(body["parameters"]["text_type"])
            return httpx.Response(200, json={"output": {"embeddings": [
                {"text_index": index, "embedding": [0.0] * index + [2.0] + [0.0] * (1023 - index)}
                for index in reversed(range(len(body["input"]["texts"])))
            ]}})

        client = httpx.Client(transport=httpx.MockTransport(provider))
        with patch.dict("os.environ", {"TEAM_SEMANTIC_EMBED_KEY": "fixture",
                                       "TEAM_SEMANTIC_EMBED_URL": semantic.MODEL_STUDIO + "/compatible-mode/v1"}):
            with patch.object(semantic.httpx, "Client", return_value=client), semantic.open_embedder() as embed:
                self.assertEqual(embed.space, semantic.ASYMMETRIC)
                first, second = embed(["first", "second"])
                query, = embed(["Which record?"], query=True)
        self.assertEqual(sent, ["document", "query"])
        self.assertEqual(first, query)
        self.assertEqual(semantic.VECTOR.unpack(first)[:2], (1.0, 0.0))
        self.assertEqual(semantic.VECTOR.unpack(second)[:2], (0.0, 1.0))
