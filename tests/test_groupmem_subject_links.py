import unittest

from examples.groupmem_episode_index import EpisodeIndex
from examples.groupmem_subject_links import SubjectLinks


def message(node, day, content, phase="Design Contract"):
    return {"msg_node": node, "timestamp": f"2026-12-{day:02d}T10:00:00", "content": content,
            "author": "Sam", "role": "engineer", "phase_name": phase, "topic": "Booking"}


class SubjectLinksTest(unittest.TestCase):
    def setUp(self):
        archive = EpisodeIndex({
            "Scheduling": [
                message("old", 1, "Was using exponential retry for tombstone signing."),
                message("earlier", 2, "Delayed the exponential retry."),
                message("anchor", 3, "Exponential retry is active. Tombstone signing needs a separate migration."),
                message("later", 4, "Delayed the exponential retry until the batch ships.", "Design Contract - Revision"),
                message("hidden_subject", 5, "Tombstone signing switches to Ed25519."),
                message("other_phase", 6, "Delayed the exponential retry.", "Other Contract"),
            ],
            "Other": [message("other_channel", 6, "Delayed the exponential retry.")],
        }, declared=True)
        self.links = SubjectLinks(archive)

    def test_phrase_search_uses_visible_words_and_allowed_forward_scope(self):
        packet = {"node": "anchor", "body": "Exponential retry is active."}
        ranks, anchors = self.links.rank("What now governs exponential retry?", [packet], {"anchor"})
        self.assertEqual(anchors, ["anchor"])
        self.assertEqual(ranks["phrases"], ["later"])
        self.assertNotIn("earlier", ranks["scope"])
        self.assertNotIn("other_phase", ranks["scope"])
        self.assertNotIn("other_channel", ranks["scope"])

    def test_unseen_body_and_already_delivered_messages_cannot_join_reader(self):
        packet = {"node": "anchor", "body": "Exponential retry is active."}
        ranks, anchors = self.links.rank("What changed in tombstone signing?", [packet], {"anchor"})
        self.assertFalse(anchors)
        self.assertTrue(all(not bank for bank in ranks.values()))
        ranks, _ = self.links.rank("What changed in exponential retry?", [packet], {"anchor", "later"})
        self.assertTrue(all("later" not in bank for bank in ranks.values()))
