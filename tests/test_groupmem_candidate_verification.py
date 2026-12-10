import json
import unittest

from examples.groupmem_candidate_verification import Assessment, choose, parse


class CandidateVerificationTests(unittest.TestCase):
    def test_refutation_requires_an_original_witness_and_a_claim_from_the_answer(self):
        answer = "Release freezes on Friday."
        sources = {"S1": "The release freeze moved to Monday."}
        row = {"source": "S1", "quote": "release freeze moved to Monday", "claim": "Friday"}
        reply = lambda item: json.dumps({"verdict": "refuted", "witnesses": [item]})
        self.assertEqual(parse(reply(row), answer, sources).verdict, "refuted")
        self.assertIsNone(parse(reply(row | {"claim": "QA sign-off"}), answer, sources))
        self.assertIsNone(parse(reply(row | {"quote": "release freeze moved to Tuesday"}), answer, sources))

    def test_explicit_open_issue_requires_both_an_abstention_and_original_wording(self):
        sources = {"S1": "The team still needs to name the regression owner."}
        missing = "The evidence does not identify the regression owner."
        payload = json.dumps({"verdict": "open", "witnesses": [{"source": "S1",
                             "quote": "still needs to name the regression owner", "claim": "regression owner"}]})
        self.assertIsNotNone(parse(payload, missing, sources))
        self.assertIsNone(parse(payload, "Jane is the regression owner.", sources))

    def test_choice_does_not_override_for_missing_review_or_disagreement(self):
        verified = Assessment("verified", (("S1", "Monday is the deadline.", "Monday"),))
        self.assertEqual(choose({"B": verified}, "A"), "A")
        votes = {"A": Assessment("insufficient"), "B": verified}
        self.assertEqual(choose(votes, "A"), "B")
        self.assertEqual(choose(votes, "A", require_refutation=True), "A")
        self.assertEqual(choose({**votes, "C": verified}, "A"), "A")
