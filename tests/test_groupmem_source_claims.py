import json
import unittest

from examples.groupmem_source_claims import request, supported_claim


class TestSourceClaims(unittest.TestCase):
    packets = [
        {"node": "Msg_4", "head": "[Engineering / owner / Msg_4]",
         "body": "For now, run the rollout in canary mode while QA finishes."},
        {"node": "Msg_5", "head": "[Engineering / QA / Msg_5]",
         "body": "The rollout approval is still waiting for sign-off."},
    ]

    def packet(self, answer, source, quote, role):
        return supported_claim(json.dumps({
            "answer": answer,
            "evidence": [{"source": source, "quote": quote, "role": role}],
        }), self.packets)

    def test_working_plan_retains_source_identity(self):
        quote = self.packets[0]["body"]
        claim = self.packet("Run a canary pending QA.", "S1", quote, "working_plan")
        self.assertEqual(claim.citations, (("Msg_4", quote, "working_plan"),))
        self.assertIn(f"S1 {self.packets[0]['head']}\n{quote}", request("What plan?", "QA", self.packets))

    def test_metadata_and_other_source_do_not_count_as_support(self):
        self.assertIsNone(self.packet("Engineering.", "S1", self.packets[0]["head"], "support"))
        self.assertIsNone(self.packet("Canary.", "S2", self.packets[0]["body"], "support"))

    def test_open_issue_cannot_support_a_concrete_answer(self):
        quote = self.packets[1]["body"]
        self.assertIsNone(self.packet("Approved.", "S2", quote, "open_issue"))
        self.assertIsNotNone(self.packet("The available evidence does not establish approval.",
                                         "S2", quote, "open_issue"))
