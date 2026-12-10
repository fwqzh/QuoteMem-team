import unittest

from examples.groupmem_listwise_trial import fixed_pool, order_results


class ListwiseReplayTests(unittest.TestCase):
    def test_each_route_can_supply_a_distinct_source(self):
        self.assertEqual(set(fixed_pool(["a", "b", "c"], ["a", "e", "f"], ["h", "i"], limit=4)),
                         {"a", "h", "b", "e"})

    def test_reversed_input_positions_map_to_original_ids(self):
        scores = [{"index": 2, "relevance_score": 0.3},
                  {"index": 0, "relevance_score": 0.3},
                  {"index": 1, "relevance_score": 0.7}]
        self.assertEqual(order_results(["c", "b", "a"], scores), ["b", "a", "c"])

    def test_incomplete_or_invalid_position_fails(self):
        with self.assertRaises(ValueError):
            order_results(["a", "b"], [{"index": 0, "relevance_score": 0.5}])
        with self.assertRaises(ValueError):
            order_results(["a"], [{"index": 0, "relevance_score": float("nan")}])
        with self.assertRaises(ValueError):
            order_results(["a"], [{"index": -1, "relevance_score": 0.0}])


if __name__ == "__main__":
    unittest.main()
