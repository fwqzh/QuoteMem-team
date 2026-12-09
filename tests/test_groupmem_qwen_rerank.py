import unittest

from examples.groupmem_qwen_rerank import shared_prefix_length, shortlist


class QwenCascadeTests(unittest.TestCase):
    def test_shortlist_alternates_and_does_not_spend_capacity_on_duplicates(self):
        self.assertEqual(shortlist(["a", "b", "c"], ["a", "x", "y", "z"], limit=4),
                         ["a", "b", "x", "c"])
        self.assertEqual(shortlist(["a"], ["b", "c", "d"], limit=7), ["a", "b", "c", "d"])
        self.assertEqual(shortlist(["a"], ["b"], limit=0), [])

    def test_cached_prefix_keeps_a_position_to_score_in_every_row(self):
        self.assertEqual(shared_prefix_length([[1, 2, 3], [1, 2, 3, 4]]), 2)
        self.assertEqual(shared_prefix_length([[1, 2, 3], [1, 4, 3]]), 1)
        self.assertEqual(shared_prefix_length([[], [1, 4, 3]]), 0)
