import unittest

from examples.groupmem_episode_index import EpisodeIndex
from examples.groupmem_phase_revisions import PhaseRevisions


def message(node, day, phase, topic, content):
    return {"msg_node": node, "timestamp": f"2026-12-{day:02d}T10:00:00", "content": content,
            "author": "Sam", "role": "engineer", "phase_name": phase, "topic": topic}


class PhaseRevisionsTest(unittest.TestCase):
    def setUp(self):
        base = "Design Booking Contract"
        revision = base + " - Revision"
        self.archive = EpisodeIndex({
            "Scheduling": [
                message("prior", 2, revision, "Booking", "Earliest conversation with an obsolete retry choice."),
                message("original", 3, base, "Booking", "Retry policy requires deterministic ordering."),
                message("old-reply", 4, base, "Booking", "Retry policy also covers duplicates."),
                message("valid", 5, revision + " 2", "Booking", "Retry policy now checks post-replay ordering."),
                message("seen", 6, revision + " 2", "Booking", "We saw the retry policy again."),
                message("other-phase", 7, "Operations Handoff", "Booking", "Retry policy is discussed informally."),
                message("other-topic", 8, revision + " 2", "Rescheduling", "Retry policy for cancelling bookings."),
            ],
            "Platform": [
                message("other-channel", 8, revision + " 2", "Booking", "Retry policy may affect another team."),
            ],
        }, declared=True)
        self.router = PhaseRevisions(self.archive)

    def test_only_later_same_topic_and_channel_revision_is_linked(self):
        root = self.archive.membership["original"]
        self.assertEqual(self.router.families[root], (self.archive.membership["valid"],))
        query = "What is the current retry policy for Design Booking Contract?"
        self.assertEqual(self.router.route(query, []), (root, "named"))
        result = self.router.candidates(query, root, {"seen"})
        self.assertEqual(result["linked"], ["valid"])
        self.assertIn("other-phase", result["topic"])
        self.assertNotIn("other-topic", result["topic"])
        self.assertNotIn("other-channel", result["topic"])

    def test_implicit_route_requires_more_than_one_independent_source(self):
        query = "What is the current retry policy?"
        self.assertIsNone(self.router.route(query, ["original", "original"]))
        self.assertEqual(self.router.route(query, ["original", "old-reply"]),
                         (self.archive.membership["original"], "opened_sources"))
        self.assertIsNone(self.router.route("Who wrote about the retries?", ["original", "old-reply"]))

    def test_question_can_request_the_original_policy(self):
        question = "What was the original policy for retries in Design Booking Contract?"
        result = self.router.candidates(question, self.archive.membership["original"], ())
        self.assertTrue(result["linked"])
        self.assertEqual(set(result["linked"]), {"original", "old-reply"})
