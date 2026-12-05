import unittest

import numpy as np

from examples.groupmem_late_interaction import maxsim


class LateInteractionTest(unittest.TestCase):
    def test_each_query_token_can_match_a_different_token(self):
        query = [[1, 0], [0, 1]]
        docs = [[[1, 0], [0, 1]], [[1, 0], [1, 0]]]
        np.testing.assert_allclose(maxsim(query, docs), [1.0, 0.5])

    def test_padding_cannot_outscore_a_negative_match(self):
        docs = [[[-1, 0]], [[0, 1], [0, -1]], []]
        scores = maxsim([[1, 0]], docs, batch_size=2)
        np.testing.assert_allclose(scores, [-1, 0, -np.inf])
        np.testing.assert_allclose(maxsim([[1, 0]], docs), scores)
