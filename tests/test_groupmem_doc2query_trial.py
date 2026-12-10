from contextlib import closing
from types import SimpleNamespace
import sqlite3
import unittest

import numpy as np

from examples.groupmem_doc2query_trial import ExpansionIndex, merge, semantic_keys
from examples.groupmem_episode_index import EpisodeIndex


def row(node, text):
    return {
        "msg_node": node, "content": text, "phase_name": "Rollout", "topic": "Delivery",
        "author": "User_1", "role": "Analyst", "timestamp": "2025-01-01T00:00:00",
    }


class Doc2QueryTrialTests(unittest.TestCase):
    def test_predicted_key_finds_its_original_id_and_respects_exclusion(self):
        archive = EpisodeIndex({"Project": [
            row("M1", "Reset the workflow after accounting checks."),
            row("M2", "Share the quarterly metrics pack."),
        ]}, declared=True)
        with closing(sqlite3.connect(":memory:")) as db:
            retrieval = ExpansionIndex(db, archive, ["M1", "M2"], {
                "M1": "When is the audit acceptance cutover?", "M2": "What is the package?",
            })
            candidates = retrieval.search("audit acceptance cutover", set())
            self.assertEqual(candidates, {"original": [], "expanded": ["M1"], "repeated_terms": [], "new_terms": ["M1"]})
            self.assertFalse(any(retrieval.search("audit acceptance cutover", {"M1"}).values()))
        self.assertNotIn("acceptance", archive.transcript.by_node["M1"].text)

    def test_duplicate_candidates_do_not_consume_multiple_slots(self):
        self.assertEqual(merge(["A", "B", "C"], ["A", "D"]), ["A", "B", "D", "C"])

    def test_empty_keys_skip_the_encoder(self):
        active, vectors = semantic_keys(None, {"A": ""}, ["A"])
        self.assertEqual(active, [])
        self.assertEqual(vectors.shape[0], 0)


    def test_repeated_predicted_queries_are_embedded_once_but_keep_both_originals(self):
        calls = []

        def encode(texts):
            calls.extend(texts)
            return np.asarray([[1.0, 0.0]])

        active, vectors = semantic_keys(SimpleNamespace(encode=encode), {"A": "one query", "B": "one query"}, ["A", "B"])
        self.assertEqual(active, ["A", "B"])
        self.assertEqual(calls, ["one query"])
        np.testing.assert_array_equal(vectors, [[1.0, 0.0], [1.0, 0.0]])


if __name__ == "__main__":
    unittest.main()
