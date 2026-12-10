import unittest

import numpy as np

from examples.groupmem_episode_index import EpisodeIndex
from examples.groupmem_relation_ranker import FEATURES, RelationRanker, fit, harvest


def turn(node, hour, body, *, author="A", reply=None, phase="Readiness Review"):
    return {"msg_node": node, "timestamp": f"2026-10-01T{hour:02}:00:00", "content": body,
            "author": author, "role": "engineer", "reply_to": reply,
            "phase_name": phase, "topic": "Blue deployment"}


class RelationRankerTest(unittest.TestCase):
    def test_deadline_in_another_clause_does_not_bind_to_requested_action(self):
        data = {"Delivery": [
            turn("separate", 8, "Canary rollout checklist is required. The audit packet is due Friday."),
            turn("bound", 9, "Canary rollout checklist is due Friday."),
        ]}
        model = RelationRanker(EpisodeIndex(data, declared=True))
        profile = model.profile("When is the canary rollout checklist due?", "A")
        other = dict(zip(FEATURES, model.features(profile, "separate")))
        correct = dict(zip(FEATURES, model.features(profile, "bound")))
        self.assertEqual(other["nonadjacent_cue"], correct["nonadjacent_cue"])
        self.assertGreater(correct["clause_bound_cue"], other["clause_bound_cue"])

    def test_training_uses_original_reply_link_and_same_phase_distractor(self):
        archive = EpisodeIndex({"Delivery": [
            turn("ask", 8, "When is the canary checklist due?"),
            turn("different", 9, "When is the canary report ready?"),
            turn("positive", 10, "The canary checklist is due Friday.", author="B", reply="ask"),
            turn("distractor", 11, "The canary report is due Monday.", author="B", reply="different"),
            turn("counterquestion", 12, "Is the canary checklist already due Monday?", author="B", reply="different"),
            turn("outside", 13, "The canary checklist is due Saturday.", author="B",
                 reply="different", phase="Archive Handoff"),
        ]}, declared=True)
        pairs = {parent: (positive, negatives) for parent, positive, negatives, *_ in harvest(archive)}
        self.assertEqual(pairs["ask"], ("positive", ["distractor"]))
        self.assertNotIn("outside", pairs["different"][1])

    def test_pairwise_weights_prefer_the_supported_feature(self):
        learned = fit(np.asarray([[0.5, -0.1], [0.4, 0.15], [0.6, -0.2]], dtype=float))
        self.assertGreater(np.asarray([0.5, 0.0]) @ learned, np.asarray([0.0, 0.5]) @ learned)


class IndependentEvidenceRankerTest(unittest.TestCase):
    def test_only_resolved_evidence_ids_enter_training(self):
        from examples.groupmem_labeled_evidence_ranker import labeled_cases, pair_differences

        archive = EpisodeIndex({"Delivery": [
            turn("one", 8, "The canary checklist is due Friday."),
            turn("two", 9, "The canary report is due Tuesday."),
        ]}, declared=True)
        rows = labeled_cases(archive, [
            ("When is the canary checklist due?", {"one"}),
            ("When is the canary checklist due?", {"one", "unavailable"}),
        ])
        self.assertEqual(len(rows), 1)
        self.assertEqual(pair_differences(rows).shape, (1, len(FEATURES)))
