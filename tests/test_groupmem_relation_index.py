from contextlib import closing
import unittest

from examples.groupmem_episode_index import EpisodeIndex
from examples.groupmem_relation_index import RelationIndex, source_relations
from examples.groupmem_relation_index_trial import protect


def message(number, body, parent=None):
    return {"msg_node": f"Msg_{number}", "timestamp": f"2025-07-01T{number:02}:00:00",
            "author": "April", "role": "Engineer", "content": body, "reply_to": parent,
            "topic": "Release readiness", "phase_name": "Infrastructure rollout"}


class TestRelationIndex(unittest.TestCase):
    def test_deadline_is_a_body_relation_not_a_timestamp(self):
        self.assertNotIn("deadline", source_relations("The Coral switch worked on Monday."))
        self.assertIn("deadline", source_relations("Complete the Coral switch test by Monday."))

    def test_matches_subject_and_relation_at_the_clause_level(self):
        archive = EpisodeIndex({"Rollout": [
            message(1, "The Coral switch telemetry traces look clean."),
            message(2, "Complete the Coral switch validation by Monday."),
        ]}, declared=True)
        with closing(RelationIndex(archive)) as index:
            hits = index.retrieve("What is the deadline for Coral switch validation?", (), typed=True)
        self.assertEqual([hit.excerpts[0].message.node for hit in hits], ["Msg_2"])
        self.assertEqual(hits[0].relations, ("deadline",))

    def test_reply_and_its_question_fit_atomically_into_remaining_space(self):
        archive = EpisodeIndex({"Rollout": [
            message(1, "Who will own Coral switch validation? Owner pending."),
            message(2, "I will own validation.", "Msg_1"),
        ]}, declared=True)
        with closing(RelationIndex(archive)) as index:
            hits = index.retrieve("Who will own Coral switch validation?", (), typed=True)
        first = hits[0]
        self.assertEqual([span.message.node for span in first.excerpts], ["Msg_1", "Msg_2"])
        occupied = ["ordinary evidence"]
        count = lambda values: sum(len(value) for value in values)
        size = sum(len(span.render()) for span in first.excerpts)
        self.assertEqual(protect(occupied, (first,), (), count, size - 1), [])
        self.assertEqual(protect(occupied, (first,), (), count, size), [[span.render() for span in first.excerpts]])
        self.assertEqual(occupied, ["ordinary evidence"])
