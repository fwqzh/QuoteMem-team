import json
import unittest

from examples.groupmem_source_previews import PreviewIndex, selection_prompt


def record(number, day, author, phase, text, *, role="Engineer", parent=None):
    return {"msg_node": f"Msg_{number}", "timestamp": f"2026-07-{day:02d}T12:00:00", "author": author,
            "phase_name": phase, "content": text, "role": role, "reply_to": parent}


class SourcePreviewTest(unittest.TestCase):
    def setUp(self):
        self.index = PreviewIndex({
            "Project": [
                record(1, 1, "Ana", "Sensor Integration", "Unrelated opening. I own the registry mapping."),
                record(2, 2, "Sam", "Sensor Integration", "Confirmed ownership: Ana manages the registry.", parent="Msg_1"),
                record(3, 3, "Sam", "Rollout Review", "The rollout registry is a separate project."),
                record(4, 4, "Lee", "Other Work", "Unrelated unadvertised message.", role="Designer"),
            ],
        })
        self.question = "What do I own in Sensor Integration?"

    def test_preview_keeps_author_and_exact_offset_within_budget(self):
        previews = self.index.previews(self.question, "Ana", [], [], len, budget=200)
        found = previews[0]
        self.assertEqual(found.node, "Msg_1")
        self.assertEqual(found.quote.quote, "I own the registry mapping.")
        self.assertIn("Ana (Engineer)", found.render())
        self.assertLessEqual(len("\n".join(item.render() for item in previews)), 200)
        self.assertIn("Asking user: Ana", selection_prompt(self.question, "Ana", previews))

    def test_open_only_uses_advertised_sources_and_direct_replies(self):
        previews = self.index.previews(self.question, "Ana", [], [], len, budget=1000)[:1]
        choice = {"open": [{"id": "Msg_4", "replies": True}, {"id": "Msg_1", "replies": True},
                           {"id": "Msg_1", "replies": True}, {"id": [], "replies": True}]}
        result = self.index.open(previews, json.dumps(choice), self.question)
        self.assertEqual([item.node for item in result], ["Msg_1", "Msg_2"])
        self.assertEqual(self.index.open(previews, "{", self.question), [])
