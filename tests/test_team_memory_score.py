"""Team Memory Score: scenario coverage and accuracy aggregation."""

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from examples.team_memory_score import latency_report, read_accuracy, run_scenarios, storage_report, team_memory_score
from quotemem_team.store import Store


class TeamMemoryScoreTest(unittest.TestCase):
    def test_permission_scenarios_all_pass(self):
        results = run_scenarios()
        self.assertEqual([item["name"] for item in results],
                         ["isolation", "alignment", "retraction", "grouping", "audience_change",
                          "role_change", "receipt", "idempotent_retry", "crash_replay",
                          "stale_contender"])
        self.assertTrue(all(item["passed"] for item in results),
                        [item for item in results if not item["passed"]])

    def test_accuracy_aggregates_domain_result_files(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "healthcare-mt-qwen4max-2k.jsonl").write_text(
                "\n".join(json.dumps({"judge_answer": answer})
                          for answer in ("Correct", "Incorrect", "Correct")) + "\n")
            (root / "finance-mt-qwen4max-2k.jsonl").write_text(
                json.dumps({"judge_answer": "Incorrect"}) + "\n")
            report = read_accuracy(root)
        self.assertEqual(report["correct"], 2)
        self.assertEqual(report["total"], 4)
        self.assertAlmostEqual(report["accuracy"], 0.5)
        self.assertEqual(report["domains"]["healthcare"], {"correct": 2, "total": 3})

    def test_latency_report_is_positive(self):
        report = latency_report(samples=5)
        self.assertEqual(report["samples"], 5)
        self.assertEqual(report["memories"], 200)
        self.assertGreater(report["build_p50_ms"], 0)
        self.assertGreaterEqual(report["build_p95_ms"], report["build_p50_ms"])
        self.assertGreater(report["validate_p50_ms"], 0)

    def test_storage_report_counts_rows_and_bytes(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            store = Store(root / "demo" / "authority")
            token = store.member("project", "alice", "member")
            with store.transaction(write=True) as db:
                actor = store.authenticate(db, "project", f"Bearer {token}")
                evidence = store.evidence(db, actor, {"quote": "stored", "source": "log:1",
                                                      "scope": "team", "evidence_mode": "quote"})
                store.publish(db, actor, {"key": "one", "assertion": "stored memory",
                                          "evidence_id": evidence["evidence_id"], "scope": "team"})
            store.close()
            report = storage_report(root)
        self.assertIn("demo", report)
        self.assertGreaterEqual(report["demo"]["memories"], 1)
        self.assertGreater(report["demo"]["total_bytes"], 0)
        self.assertGreater(report["demo"]["bytes_per_memory"], 0)

    def test_score_is_accuracy_times_correctness(self):
        self.assertAlmostEqual(team_memory_score(0.59, 1.0), 0.59)
        self.assertEqual(team_memory_score(0.682, 0.0), 0.0)
        self.assertIsNone(team_memory_score(None, 1.0))
        self.assertIsNone(team_memory_score(0.59, None))


if __name__ == "__main__":
    unittest.main()
