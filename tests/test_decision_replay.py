"""Budget reservations and reproducible review without external calls."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from examples import benchmark_decision_semantics as bench


class ReplayTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.text = "We moved to a single queue"
        self.batch = [("Finance/m", None, self.text, None)]

    @staticmethod
    def reply(**data):
        return {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(data)}}],
                "usage": {"prompt_tokens": 100, "completion_tokens": 30}}

    def test_in_flight_reservations_prevent_overspend_on_restart(self):
        bench.append(self.root / "ledger.jsonl", {"id": 1, "reserve": 100000})
        runner = bench.Replay(self.root, "fixture", 0.10)
        with patch.object(runner.provider, "complete") as provider:
            runner.call(0, self.batch)
            provider.assert_not_called()
        self.assertEqual(bench.cost(self.root)["upper_cny"], 0.1)

    def test_both_passes_required_and_only_chat_sent(self):
        runner = bench.Replay(self.root, "fixture", 1)
        extraction = self.reply(items=[{"i": 0, "decision": self.text, "kind": "change"}])
        review = self.reply(keep=[{"i": 0, "kind": "decision"}])
        with patch.object(runner.provider, "complete", side_effect=[extraction, review]) as provider:
            runner.call(0, self.batch)
            report = bench.evaluate(None, self.root, [self.batch], set())
            self.assertFalse(report["complete"])
            self.assertNotIn("combined", report)
            jobs = bench.screening([self.batch], bench.completed(runner.results, [self.batch]))
            bench.review_protocol(self.root, jobs, freeze=True)
            runner.call(0, self.batch, jobs[0])
            for call in provider.call_args_list:
                self.assertNotIn("Finance/m", json.dumps(call.args[0]))
                self.assertNotIn("is_decision_point", json.dumps(call.args[0]))
        row = {"content": self.text, "msg_node": "m", "is_decision_point": True, "decision_type": "changed"}
        with patch.object(bench, "read_data", return_value=[("Finance", "channel", row)]):
            result = bench.evaluate(None, self.root, [self.batch], set())
        self.assertTrue(result["complete"])
        self.assertEqual(result["combined"]["all"]["change_hits"], 1)
        self.assertEqual(result["strict_change"]["hits"], 0)
        self.assertEqual(result["cost"]["charged"], 1140)
        self.assertEqual(result["cost"]["reserved"], 0)
        with self.assertRaises(ValueError):
            bench.review_protocol(self.root, {})
