import unittest

from examples.groupmem_phrase_paths import PhrasePaths, source_keys
from examples.groupmem_updates import TranscriptIndex


def message(number, text, parent=None):
    return {"msg_node": f"Msg_{number}", "timestamp": f"2025-07-01T{number:02}:00:00",
            "author": "June", "role": "Engineer", "content": text, "reply_to": parent}


class TestPhrasePaths(unittest.TestCase):
    def test_source_keys_do_not_cross_sentence_or_line_boundaries(self):
        keys = set(source_keys("Coral switch. Cinnamon packet\nFalcon tests"))
        self.assertIn(("coral", "switch"), keys)
        self.assertIn(("cinnamon", "packet"), keys)
        self.assertNotIn(("switch", "cinnamon"), keys)
        self.assertNotIn(("packet", "falcon"), keys)

    def test_second_hop_joins_through_a_different_source_phrase(self):
        index = TranscriptIndex({
            "Rollout": [message(1, "Coral switch validation uses cinnamon packet.")],
            "Testing": [message(2, "Cinnamon packet describes graphite contract.")],
            "Security": [message(3, "Graphite contract requires Blake's signature.")],
        })
        result = PhrasePaths(index).rank("Who signs for coral switch validation?",
                                         {"Msg_1": index.by_node["Msg_1"].text})
        self.assertTrue(any(path.nodes == ("Msg_1", "Msg_2", "Msg_3") for path in result))

    def test_hidden_portion_and_unavailable_messages_cannot_extend_a_path(self):
        index = TranscriptIndex({
            "Rollout": [message(1, "Coral switch validation uses cinnamon packet.")],
            "Testing": [message(2, "Cinnamon packet requires Blake's signature.", "Msg_1")],
        })
        retriever = PhrasePaths(index)
        self.assertEqual(retriever.rank("Who signs for coral switch validation?",
                                        {"Msg_1": "Coral switch validation."}), ())
        self.assertEqual(retriever.rank("Who signs for coral switch validation?",
                                        {"Msg_1": index.by_node["Msg_1"].text}, {"Msg_2"}), ())
