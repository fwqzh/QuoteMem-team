import unittest

from examples.groupmem_episode_index import EpisodeIndex
from examples.groupmem_scoped_reader import ScopedReader, status
from examples.groupmem_source_spans import SourceSpan


def message(number, text, phase, parent=None):
    return {"msg_node": f"Msg_{number}", "timestamp": f"2025-01-01T{number:02}:00:00",
            "author": "Lou", "role": "Release Manager", "content": text, "reply_to": parent,
            "phase_name": phase, "topic": "Release review"}


class TestScopedReader(unittest.TestCase):
    def test_focus_marks_explicit_replacement_and_omits_cross_scope_decisions(self):
        archive = EpisodeIndex({"Delivery": [
            message(1, "We agreed the coral recovery gate uses manual checks.", "Canary deployment"),
            message(2, "Replaced the coral recovery gate manual checks with automatic checks.",
                    "Canary deployment", "Msg_1"),
            message(3, "New plan: the coral recovery gate uses two approvals.", "Regional migration", "Msg_1"),
        ]}, declared=True)
        resolver = ScopedReader(archive)
        input_passages = [item.render() for item in archive.transcript.by_node.values()]
        count = lambda values: sum(len(value.split()) for value in values)
        scoped = resolver.focus("What is the current plan for the coral recovery gate during Canary deployment?",
                                "Lou", input_passages, count)
        self.assertIsNotNone(scoped)
        self.assertEqual(scoped["source_ids"], ["Msg_1", "Msg_2"])
        self.assertIn("explicitly revised in a displayed reply", "\n".join(scoped["cards"]))
        self.assertNotIn("two approvals", "\n".join(scoped["cards"]))

    def test_exact_displayed_range_and_open_issue(self):
        original = "Coral recovery depends on routing. Please name a backup owner."
        archive = EpisodeIndex({"Delivery": [message(1, original, "Canary deployment")]}, declared=True)
        source = archive.transcript.by_node["Msg_1"]
        card = SourceSpan(source, original.index("Please"), len(original))
        reader = ScopedReader(archive)
        self.assertEqual(reader.displayed([card.render()]), (card,))
        self.assertEqual(status(card.quote), "open request")
