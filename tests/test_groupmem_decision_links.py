import json
import unittest

from examples.groupmem_decision_links import predecessor_candidates, validate
from examples.groupmem_episode_index import EpisodeIndex


def source(node, day, body, *, parent=None, phase="Release validation"):
    return {"msg_node": node, "timestamp": f"2026-12-{day:02d}T10:00:00", "author": "Ravi",
            "role": "QA", "phase_name": phase, "content": body, "reply_to": parent}


class DecisionLinksTest(unittest.TestCase):
    def setUp(self):
        self.sources = EpisodeIndex({"release": [
            source("Msg_1", 1, "Team agreed to keep the rollout window on Friday."),
            source("Msg_2", 2, "Different rollout window on Friday for the earlier team."),
            source("Msg_3", 3, "Change to the earlier decision: move the rollout window from Friday to **Tuesday at noon**.",
                   parent="Msg_1"),
            source("Msg_4", 3, "Proposed change to the earlier decision: Tuesday at noon.", parent="Msg_1"),
            source("Msg_5", 4, "Change plan: move the rollout window to next week.", phase="Beta"),
        ]}, declared=True)
        self.messages = self.sources.transcript.by_node

    def test_parent_is_reserved_and_revision_cue_is_preserved(self):
        change = self.messages["Msg_3"]
        candidates = predecessor_candidates(self.sources, change, limit=1)
        self.assertEqual([m.node for m in candidates], ["Msg_1"])
        response = json.dumps({"previous": "Msg_1", "old": "rollout window on Friday",
                               "new": "move the rollout window from Friday to Tuesday at noon"})
        result = validate(self.sources, change, candidates, response)
        self.assertIn("Change to the earlier decision", result.later.quote)
        self.assertIn("**Tuesday at noon", result.later.quote)
        self.assertEqual(result.previous.quote, "rollout window on Friday")

    def test_selected_value_cannot_drop_an_explicit_proposal_or_cross_a_phase(self):
        response = json.dumps({"previous": "Msg_1", "old": "rollout window on Friday",
                               "new": "Tuesday at noon"})
        self.assertIsNone(validate(self.sources, self.messages["Msg_4"], [self.messages["Msg_1"]], response))
        self.assertIsNone(validate(self.sources, self.messages["Msg_5"], [self.messages["Msg_1"]], response))

    def test_proposal_marker_before_the_selected_clause_is_respected(self):
        m = source("Msg_9", 4, "Change plan: Friday is cramped. Proposal: **rollout window is Wednesday.**",
                   parent="Msg_1")
        a = EpisodeIndex({"release": [
            source("Msg_1", 1, "Team agreed to keep the rollout window on Friday."), m
        ]}, declared=True)
        prior, change = (a.transcript.by_node[key] for key in ("Msg_1", "Msg_9"))
        response = json.dumps({"previous": prior.node, "old": "rollout window on Friday",
                               "new": "rollout window is Wednesday"})
        self.assertIsNone(validate(a, change, [prior], response))

    def test_quote_recovery_cannot_change_numeric_separators(self):
        from dataclasses import replace
        from examples.groupmem_decision_links import exact_span

        message = replace(self.messages["Msg_3"], text="Cutoff is **3.5 ms** for the canary.")
        self.assertEqual(exact_span(message, "Cutoff is 3.5 ms").quote, "Cutoff is **3.5 ms")
        self.assertIsNone(exact_span(message, "Cutoff is 3/5 ms"))
