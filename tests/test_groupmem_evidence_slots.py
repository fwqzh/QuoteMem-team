import json
import unittest

from examples.groupmem_evidence_inquiry import ArchiveCatalog
from examples.groupmem_evidence_slots import PLAN, PICK, investigate_requirements


class EvidenceSlotsTest(unittest.TestCase):
    def setUp(self):
        self.catalog = ArchiveCatalog({
            "Rollout": [
                {"msg_node": "Msg_1", "timestamp": "2026-06-01T12:00:00", "author": "Nia", "role": "Lead",
                 "content": "In the first pass the checkpoint was Friday.", "phase_name": "Pilot"},
                {"msg_node": "Msg_2", "timestamp": "2026-06-02T12:00:00", "author": "Ren", "role": "Owner",
                 "content": "The automation handoff is now Monday morning.", "phase_name": "Pilot"},
                {"msg_node": "Msg_3", "timestamp": "2026-06-03T12:00:00", "author": "Nia", "role": "Lead",
                 "content": "I approved the equipment checklist.", "phase_name": "Validation"},
            ]
        })
        self.visible = [self.catalog.index.by_node["Msg_1"].render(), "Existing note A", "Existing note B"]

    def investigate(self, responder):
        return investigate_requirements(self.catalog, "When is the automation handoff?", "Nia", "Friday",
                                        self.visible, responder, len, lambda values: len("\n".join(values)), 1500)

    def test_requires_quote_from_the_corresponding_search_and_keeps_original_context(self):
        def responder(stage, system, prompt):
            if stage == "requirements":
                self.assertEqual(system, PLAN)
                self.assertIn("Draft answer: Friday", prompt)
                return json.dumps({"needs": [
                    {"fact": "Time of the handoff", "searches": [{"query": "automation handoff", "phase": "Pilot"}]},
                    {"fact": "Approval owner", "searches": [{"query": "approved checklist", "phase": "Validation"}]},
                ]})
            self.assertEqual(system, PICK)
            self.assertIn("The automation handoff is now Monday morning.", prompt)
            self.assertIn("I approved the equipment checklist.", prompt)
            return json.dumps({"evidence": [
                {"need": 1, "id": "Msg_2", "quote": "automation handoff is now Monday morning"},
                {"need": 1, "id": "Msg_3", "quote": "I approved the equipment checklist."},
            ]})

        result = self.investigate(responder)
        self.assertEqual([row["id"] for row in result["citations"]], ["Msg_2"])
        self.assertEqual(result["passages"][:3], self.visible)
        self.assertIn("Monday morning", result["passages"][3])
        self.assertEqual(result["searches"], 2)

    def test_empty_plan_uses_current_evidence_without_another_call(self):
        stages = []

        def responder(stage, system, prompt):
            stages.append(stage)
            return '{"needs":[]}'

        self.assertEqual(self.investigate(responder)["passages"], self.visible)
        self.assertEqual(stages, ["requirements"])
