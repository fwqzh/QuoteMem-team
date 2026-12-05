"""Exercise linked source recall and invalidation through the Room API."""

import unittest

from quotemem_team import semantic
from quotemem_team.__main__ import handler
from quotemem_team.client import WorkspaceClient
from quotemem_team.store import encode
from test_intake import RoomIntakeFixture


class EvidencePathTest(RoomIntakeFixture, unittest.TestCase):
    def test_hybrid_recall_follows_same_room_support_and_refresh_withdraws_it(self):
        self.lead.post("rooms", {"room_id": "support"})
        for principal in ("alice", "bob"):
            self.lead.post("rooms/support/members", {"principal": principal, "role": "member"})

        def publish(key, quote, *, scope="room:support", parents=()):
            evidence = self.evidence(quote, scope)
            result = self.human.post("memories", {
                "scope": scope, "key": key, "assertion": quote, "evidence_id": evidence,
                "depends_on": list(parents), "allow_declared": True,
            })
            self.human.post(f"memories/{result['revision_id']}/confirm", {})
            return evidence, result["revision_id"]

        source, support = publish("temperature", "Keep the cabinet below 22 C.")
        _, foreign = publish("workflow", "An unrelated workspace-wide audit workflow.", scope="team")
        _, seed = publish("bicycle", "Use a bicycle for the emergency shipment.", parents=(foreign, support))
        packed = semantic.VECTOR.pack(1.0, *([0.0] * 1023))
        with self.store.transaction(write=True) as db:
            db.execute("INSERT INTO room_memory_vectors(revision_id,workspace,room_id,vector) VALUES (?,?,?,?)",
                       (seed, "project", "support", packed))

        def embed(texts, **options):
            return [packed] * len(texts)

        server = self.start_server(handler(self.store, embed=embed))
        hybrid = WorkspaceClient(f"http://127.0.0.1:{server.server_port}", "project", self.dsh.token)
        selector = {"room_id": "support", "query": "bicycle", "shared_only": True, "max_items": 3, "budget_bytes": 1500}
        base = self.dsh.post("contexts", selector)
        self.assertEqual([item["revision_id"] for item in base["items"]], [seed])
        view = hybrid.post("contexts", selector)
        self.assertEqual(view["retrieval_mode"], "hybrid")
        self.assertEqual([item["revision_id"] for item in view["items"]], [seed, support])
        self.assertLessEqual(len(encode(view["items"]).encode()), selector["budget_bytes"])
        short = hybrid.post("contexts", {**selector, "budget_bytes": len(encode(base["items"]).encode())})
        self.assertEqual([item["revision_id"] for item in short["items"]], [seed])
        single = hybrid.post("contexts", {**selector, "max_items": 1})
        self.assertEqual([item["revision_id"] for item in single["items"]], [seed])

        receipt = self.human.post(f"evidence/{source}/withdraw", {})
        self.assertIn("receipt_id", receipt)
        chain = self.human.post(f"receipts/{receipt['receipt_id']}/read", {})
        self.assertEqual(chain["segments"][0]["delivery_count"], 5)
        with self.store.transaction() as db:
            delivered = db.execute("SELECT revision_id FROM context_deliveries WHERE context_id=?", (view["context_id"],))
            self.assertEqual({row["revision_id"] for row in delivered}, {seed, support})
        refreshed = hybrid.post(f"contexts/{view['context_id']}/refresh", {"generation": 1})
        self.assertEqual(set(refreshed["remove"]), {seed, support})
        self.assertEqual(refreshed["order"], [])
