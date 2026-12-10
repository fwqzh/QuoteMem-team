import unittest

from examples.groupmem_bridge_feedback import candidate_banks
from examples.groupmem_updates import TranscriptIndex


def message(node, author, content):
    return {"msg_node": node, "timestamp": "2026-12-03T10:00:00",
            "author": author, "role": "engineer", "content": content}


class BridgeFeedbackTest(unittest.TestCase):
    def test_two_authors_can_connect_a_message_using_different_terminology(self):
        index = TranscriptIndex({
            "Scheduling": [
                message("a", "Kim", "Retry window depends on copper token sentinel."),
                message("b", "Lee", "Retry window requires copper token sentinel validation."),
                message("c", "Kim", "Retry window remains unchanged."),
            ],
            "Platform": [
                message("fresh", "Jo", "The copper token sentinel expires after two replay attempts."),
            ],
        })
        banks, words = candidate_banks(index, "How large is the retry window?", ["a", "b"], {"a", "b"})
        self.assertEqual(set(words), {"copper", "token", "sentinel"})
        self.assertEqual(banks["direct"], ["c"])
        self.assertEqual(banks["expanded"], ["fresh"])
        self.assertEqual(banks["mixed"], ["fresh", "c"])

    def test_repetition_by_one_author_does_not_supply_corroboration(self):
        index = TranscriptIndex({"Scheduling": [
            message("a", "Kim", "Retry window uses copper sentinel."),
            message("b", "Kim", "Retry window uses copper sentinel again."),
            message("fresh", "Jo", "The copper sentinel is due tomorrow."),
        ]})
        banks, words = candidate_banks(index, "How large is the retry window?", ["a", "b"], {"a", "b"})
        self.assertEqual(words, [])
        self.assertEqual(banks["mixed"], banks["direct"])
