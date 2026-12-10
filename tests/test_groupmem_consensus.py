import unittest

from examples.groupmem_consensus import Candidate, agrees, choose


class ConsensusTests(unittest.TestCase):
    def test_votes_from_the_same_retriever_family_do_not_override(self):
        primary = Candidate("primary", "a", "Thursday", frozenset({"m1", "m2"}))
        left = Candidate("left", "b", "Friday", frozenset({"m3", "m4"}))
        right = Candidate("right", "b", "Friday", frozenset({"m5", "m6"}))
        selected, _ = choose([primary, left, right], "primary")
        self.assertEqual(selected, primary)

    def test_distinct_originals_enable_two_family_agreement(self):
        primary = Candidate("primary", "a", "Thursday", frozenset({"m1", "m2"}))
        left = Candidate("left", "b", "Friday", frozenset({"m3", "m4"}))
        right = Candidate("right", "c", "Friday.", frozenset({"m5", "m6"}))
        selected, counts = choose([primary, left, right], "primary")
        self.assertEqual(selected, left)
        self.assertEqual(counts["left"], 2)

        duplicate = Candidate("right", "c", "Friday.", left.originals)
        selected, _ = choose([primary, left, duplicate], "primary")
        self.assertEqual(selected, primary)

    def test_similar_claims_with_different_values_do_not_agree(self):
        original = "Freeze the selector for the current validation cycle after the QA review at 10am."
        self.assertTrue(agrees(original, original.rstrip(".")))
        self.assertFalse(agrees(original, original.replace("10am", "11am")))
        self.assertFalse(agrees(original, original.replace("after", "before")))
