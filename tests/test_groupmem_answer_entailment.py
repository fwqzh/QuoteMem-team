import unittest

from examples.groupmem_answer_entailment import (
    aggregate, answer_claims, choose, claim_witnesses, excerpts, preserves_date_precision, witness_matches,
)


class AnswerEntailmentTest(unittest.TestCase):
    def test_short_answer_keeps_the_requested_relation(self):
        self.assertEqual(
            answer_claims("Who was responsible for approving the rollout?", "QA lead"),
            ("QA lead was responsible for approving the rollout.",),
        )
        self.assertEqual(
            answer_claims("What was the approved rollout date?", "2025-08-07"),
            ("the approved rollout date was 2025-08-07.",),
        )

    def test_excerpts_are_contiguous_and_distinct_sources_share_the_budget(self):
        bodies = [
            {"node": "a", "body": "The deployment is an open question. QA owns the checklist."},
            {"node": "b", "body": "QA owns the deployment approval and keeps the checklist."},
            {"node": "c", "body": "QA reviews the quarterly accounts."},
        ]
        visible = excerpts(bodies)
        for excerpt in visible:
            self.assertIn(excerpt.text, next(row["body"] for row in bodies if row["node"] == excerpt.node))
        tokens = {word: 1.0 for excerpt in visible for word in excerpt.words}
        selected = claim_witnesses("Who owns the deployment approval?", "QA owns the deployment approval.",
                                   visible, tokens, limit=2)
        self.assertEqual([item.node for item in selected], ["b", "a"])

    def test_weak_or_contradicted_alternative_keeps_current_answer(self):
        self.assertIsNone(aggregate([[(0.05, 0.90)], []]))
        self.assertLess(aggregate([[(0.80, 0.10)]]), 0)
        self.assertEqual(choose({"primary": 0.61, "other": 0.65}, "primary"), "primary")
        self.assertEqual(choose({"primary": 0.21, "other": 0.82}, "primary"), "other")

    def test_value_guard_uses_dates_in_the_message_and_resolves_relative_date(self):
        timestamp = "2025-08-06T13:00:00"
        self.assertTrue(witness_matches("QA posts the report on 2025-08-07.", "QA posts the report tomorrow.", timestamp))
        self.assertFalse(witness_matches("QA posts the report on 2025-08-06.", "QA posts the report tomorrow.", timestamp))
        self.assertFalse(witness_matches("The link is https://docs.example/launch.", "See https://docs.example/other.", timestamp))

    def test_requested_date_precision_is_not_lost_on_switch(self):
        self.assertFalse(preserves_date_precision("What is the deadline (YYYY-MM-DD)?", "2025-08-07.", "Thursday."))
        self.assertTrue(preserves_date_precision("Who owns it?", "2025-08-07.", "QA."))
