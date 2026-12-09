import json
import unittest

from examples.groupmem_claim_review import eligible, review


class ClaimReviewTest(unittest.TestCase):
    def setUp(self):
        self.sources = {"S1": "Risk will name the backup reviewer.", "S2": "Avery is our primary reviewer."}
        self.record = {"decision": "correct", "reason": "wrong_relation", "anchor": "Risk",
                       "witness": {"source": "S1", "quote": self.sources["S1"]},
                       "correction": {"source": "S2", "quote": self.sources["S2"], "value": "Avery"}}

    def test_requires_evidence_for_both_roles(self):
        self.assertEqual(review("Risk", json.dumps(self.record), self.sources).answer, "Avery")
        self.assertEqual(review("Risk", json.dumps(self.record), {"S1": self.sources["S1"]}).answer, "Risk")
        self.assertEqual(review("IT", json.dumps(self.record), self.sources).answer, "IT")

    def test_an_unresolved_field_needs_a_visible_witness(self):
        item = {**self.record, "decision": "withdraw", "reason": "open_slot"}
        self.assertEqual(review("Risk", json.dumps(item), self.sources).decision, "withdraw")
        item["witness"] = self.record["correction"]
        self.assertEqual(review("Risk", json.dumps(item), self.sources).decision, "keep")
        self.assertFalse(eligible("Not supported by the retrieved passages."))

    def test_source_formats_preserve_phase_and_reject_an_unmapped_body(self):
        from examples.groupmem_claim_review import ReviewSources
        from examples.groupmem_episode_index import EpisodeIndex

        source = {"msg_node": "Msg_1", "timestamp": "2026-12-09T10:00:00", "author": "Ravi",
                  "role": "QA", "content": "Risk will name the backup.\nAvery is the primary.", "phase_name": "Pilot"}
        archive = EpisodeIndex({"release": [source]}, declared=True)
        sources = ReviewSources(archive)
        head = "[user=Ravi / channel=release / phase_name=Pilot / msg_node=Msg_1]"
        window = "release / Msg_1\nrelease\n2026-12-09T10:00:00 Ravi (QA): Risk will name the backup."
        records = sources.packets([head + "\n" + source["content"], window,
                                   archive.transcript.by_node["Msg_1"].render() + "\nConversation phase: Pilot"])
        self.assertEqual(len(records), 3)
        self.assertEqual(records[0]["head"], head)
        self.assertIn("Pilot", records[2]["head"])
        self.assertNotIn("Pilot", records[2]["body"])
        with self.assertRaises(ValueError):
            sources.packets([window.replace("the backup", "the primary")])
