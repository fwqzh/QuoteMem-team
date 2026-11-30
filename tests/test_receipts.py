import copy
import json
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from urllib.error import HTTPError

from quotemem_team import receipts
from quotemem_team.quotemem import enqueue_withdrawal, run_withdrawals
from quotemem_team.store import Problem, digest
from test_intake import RoomIntakeFixture


SENSITIVE = "unique withdrawal proof sentinel"


class WithdrawalReceiptTest(RoomIntakeFixture, unittest.TestCase):
    def setUp(self):
        super().setUp()
        folder = Path(self.enterContext(TemporaryDirectory()))
        private = folder / "signer.pem"
        public = folder / "public.pem"
        receipts.keygen(private, public)
        self.public_key = public.read_bytes()
        self.enterContext(patch.dict(os.environ, {"TEAM_RECEIPT_SIGNING_KEY": str(private)}))

    def share(self, source, key, **fields):
        memory = self.human.post("memories", {"key": key, "assertion": SENSITIVE, "scope": "team",
                                 "evidence_id": source, "allow_declared": True, **fields})
        self.human.post(f"memories/{memory['revision_id']}/confirm", {})
        return memory

    def test_atomic_cascade_with_signed_export_and_no_body_or_reader_identifiers(self):
        source = self.evidence(SENSITIVE, "team")
        other = self.evidence("unrelated", "team")
        parent = self.share(source, "parent")
        child = self.share(other, "child", depends_on=[parent["revision_id"]])
        control = self.share(other, "control")
        before = self.dsh.post("contexts", {"query": SENSITIVE})
        route = f"evidence/{source}/withdraw"
        with patch("quotemem_team.receipts.append", side_effect=Problem(503, "test_failure")):
            with self.assertRaises(HTTPError):
                self.human.post(route, {}, operation_id="retract-1")
        self.assertEqual(self.human.post(f"evidence/{source}/read", {})["quote"], SENSITIVE)
        result = self.human.post(route, {}, operation_id="retract-1")
        self.assertEqual(self.human.post(route, {}, operation_id="retract-1"), result)
        with self.assertRaises(HTTPError) as conflict:
            self.human.post(route, {"reason_code": "obsolete"}, operation_id="retract-1")
        self.assertEqual(conflict.exception.code, 409)
        self.assertEqual(result["stage"], "local_retracted")
        path = f"receipts/{result['receipt_id']}"
        public = self.human.post(f"{path}/read", {})
        self.assertTrue(receipts.verify(public, self.public_key)["terminal"])
        self.assertTrue(self.human.post(f"{path}/verify", {"receipt": public})["is_current"])
        shared = {item["revision_id"]: item for item in self.human.post("memories/mine", {})["items"]}
        self.assertEqual(shared[parent["revision_id"]]["withdrawal_receipt"]["receipt_id"], result["receipt_id"])
        self.assertNotIn("withdrawal_receipt", shared[control["revision_id"]])
        with self.assertRaises(HTTPError) as unauthorized:
            self.dsh.post(f"{path}/read", {})
        self.assertEqual(unauthorized.exception.code, 404)
        with self.store.transaction() as db:
            internal = receipts.read(db, result["receipt_id"], internal=True)["segments"][0]
        self.assertEqual(set(internal["derived_revision_ids"]), {parent["revision_id"], child["revision_id"]})
        self.assertEqual(internal["derived_count"], 2)
        self.assertGreater(internal["served_after_seq"], 0)
        self.assertEqual(public["segments"][0]["recipient_count"], 1)
        for value in (SENSITIVE, '"assertion"', '"quote"', '"alice"', '"bob"', before["context_id"]):
            self.assertNotIn(value, json.dumps(public))
        updated = self.dsh.post(f"contexts/{before['context_id']}/refresh", {"generation": 1})
        self.assertEqual(updated["order"], [control["revision_id"]])

        tampered = copy.deepcopy(public)
        stage = tampered["segments"][0]
        stage["derived_count"] = 99
        stage["digest"] = digest({k: v for k, v in stage.items() if k != "digest"})
        tampered["digest"] = stage["digest"]
        self.assertFalse(receipts.verify(tampered, self.public_key)["verified"])

    def bound_evidence(self, label):
        source = self.evidence(SENSITIVE, "private")
        with self.store.transaction(write=True) as db:
            db.execute("INSERT INTO quotemem_bindings VALUES (?,?,?,?,?,0)",
                       (source, "http://127.0.0.1:8001", "fixture", label, "version"))
        return source

    def test_failed_worker_retry_confirmed_and_public_prefix_is_stale(self):
        queued = enqueue_withdrawal(self.store, self.bound_evidence("one"))
        route = f"receipts/{queued['receipt_id']}"
        self.assertEqual(queued["stage"], "upstream_pending")
        with patch("quotemem_team.quotemem.forget_job", side_effect=Problem(502, "quotemem_unavailable")):
            self.assertEqual(run_withdrawals(self.store, "http://127.0.0.1:8001")["outstanding"], 1)
        before = self.human.post(f"{route}/read", {})
        status = receipts.verify(before, self.public_key)
        self.assertEqual((status["stage"], status["reason"], status["terminal"]), ("upstream_failed", "pending", False))
        self.assertFalse(status["verified"])
        self.assertTrue(status["integrity_verified"])
        self.assertTrue(self.human.post(f"{route}/verify", {"receipt": before})["is_current"])
        self.assertGreater(before["segments"][-1]["retry_at_ms"], before["segments"][-1]["created_at_ms"])
        with patch("quotemem_team.quotemem.forget_job", return_value="upstream_confirmed") as worker:
            self.assertEqual(run_withdrawals(self.store, "http://127.0.0.1:8001")["outstanding"], 1)
            worker.assert_not_called()
            with self.store.transaction(write=True) as db:
                db.execute("UPDATE quote_withdrawal_schedule SET retry_at=0")
            self.assertEqual(run_withdrawals(self.store, "http://127.0.0.1:8001")["done"], 1)
        current = self.human.post(f"{route}/read", {})
        self.assertEqual(current["segments"][:-1], before["segments"])
        self.assertEqual(receipts.verify(current, self.public_key)["stage"], "upstream_confirmed")
        self.assertFalse(self.human.post(f"{route}/verify", {"receipt": before})["is_current"])

    def test_revision_conflict_requires_explicit_revision_after_review(self):
        queued = enqueue_withdrawal(self.store, self.bound_evidence("changed"))
        ref = queued["receipt_id"]
        with patch("quotemem_team.quotemem.forget_job", side_effect=Problem(409, "quotemem_revision_changed")) as worker:
            self.assertEqual(run_withdrawals(self.store, "http://127.0.0.1:8001")["outstanding"], 1)
            self.assertEqual(run_withdrawals(self.store, "http://127.0.0.1:8001")["outstanding"], 1)
            self.assertEqual(worker.call_count, 1)
        result = self.human.post(f"receipts/{ref}/read", {})
        self.assertEqual(result["stage"], "upstream_needs_review")
        self.assertEqual(result["segments"][-1]["reason_code"], "quotemem_revision_changed")
        self.assertFalse(receipts.verify(result, self.public_key)["terminal"])
        with self.store.transaction(write=True) as db:
            with self.assertRaises(Problem) as missing:
                receipts.retry_upstream(db, ref)
            self.assertEqual(missing.exception.code, "expected_revision_required")
            self.assertEqual(receipts.retry_upstream(db, ref, "updated")["stage"], "upstream_pending")
        with patch("quotemem_team.quotemem.forget_job", return_value="upstream_confirmed") as worker:
            self.assertEqual(run_withdrawals(self.store, "http://127.0.0.1:8001")["done"], 1)
            self.assertEqual(worker.call_args.args[0]["revision_id"], "updated")

    def test_explicit_skip_leaves_upstream_unattempted(self):
        queued = enqueue_withdrawal(self.store, self.bound_evidence("skip"))
        with self.store.transaction(write=True) as db:
            receipts.skip_upstream(db, queued["receipt_id"])
        with patch("quotemem_team.quotemem.forget_job") as worker:
            result = run_withdrawals(self.store, "http://127.0.0.1:8001")
            worker.assert_not_called()
        self.assertEqual(result["outstanding"], 0)
        public = self.human.post(f"receipts/{queued['receipt_id']}/read", {})
        self.assertEqual(receipts.verify(public, self.public_key)["stage"], "upstream_skipped")
        self.assertEqual(public["segments"][-1]["reason_code"], "operator_skipped")

        source = self.bound_evidence("direct-skip")
        local = self.human.post(f"evidence/{source}/withdraw", {})
        with self.store.transaction(write=True) as db:
            receipts.skip_upstream(db, local["receipt_id"])
        with self.assertRaises(Problem) as skipped:
            enqueue_withdrawal(self.store, source)
        self.assertEqual(skipped.exception.code, "upstream_previously_skipped")
