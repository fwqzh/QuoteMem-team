import unittest
from contextlib import closing
import sqlite3
from types import SimpleNamespace

import numpy as np

from examples.groupmem import ROOM, WORKSPACE
from examples.groupmem_dense_replay import dense_order, export_cached_room, select_dense_sources
from quotemem_team.semantic import ASYMMETRIC


class DenseReplayTest(unittest.TestCase):
    def test_normalized_similarity_has_stable_ties(self):
        docs = np.array([[1, 0], [0, 1], [1, 0]])
        queries = np.array([[1, 0], [0, 1]])
        self.assertEqual(dense_order(docs, queries, depth=2).tolist(), [[0, 2], [1, 0]])

    def test_selection_appends_exact_saved_passages_and_rejects_unknown_ids(self):
        inputs = ("When is rollout?", "Mara", ["Monday was discussed."],
                  ["Planning / Msg_1\nConfirmed for Wednesday.", "Planning / Msg_2\nNext topic."])
        count = lambda parts: len("\n\n".join(parts))
        result = select_dense_sources(*inputs, lambda s, u: '{"ids":["source-1"]}', len, count)
        self.assertEqual(result, [*inputs[2], inputs[3][0]])
        unknown = select_dense_sources(*inputs, lambda s, u: '{"ids":["made-up"]}', len, count)
        self.assertEqual(unknown, inputs[2])

    def test_cached_export_restricts_room_and_skips_withdrawn_evidence(self):
        with closing(sqlite3.connect(":memory:")) as db:
            db.executescript("""
                CREATE TABLE room_memory_vectors(revision_id,workspace,room_id,vector,space);
                CREATE TABLE versions(id,memory_id,evidence_id,assertion,state);
                CREATE TABLE memories(id,current,workspace,scope);
                CREATE TABLE evidence(id,workspace,scope,source,withdrawn);
                CREATE TABLE context_query_vectors(context_id,vector,space);
                CREATE TABLE contexts(id,query,workspace);
                CREATE TABLE context_room_filters(context_id,room_id);
            """)
            vector = np.array([0, 1], dtype="<f4").tobytes()
            for number, room, withdrawn in [(1, ROOM, 0), (2, "outside", 0), (3, ROOM, 1)]:
                scope = f"room:{room}"
                db.execute("INSERT INTO room_memory_vectors VALUES (?,?,?,?,?)",
                           (number, WORKSPACE, room, vector, ASYMMETRIC))
                db.execute("INSERT INTO versions VALUES (?,?,?,?,?)",
                           (number, number, number, f"quote {number}", "confirmed"))
                db.execute("INSERT INTO memories VALUES (?,?,?,?)", (number, number, WORKSPACE, scope))
                db.execute("INSERT INTO evidence VALUES (?,?,?,?,?)", (number, WORKSPACE, scope, "source", withdrawn))
            db.execute("INSERT INTO contexts VALUES (?,?,?)", (1, "query", WORKSPACE))
            db.execute("INSERT INTO context_room_filters VALUES (?,?)", (1, ROOM))
            db.execute("INSERT INTO context_query_vectors VALUES (?,?,?)", (1, vector, ASYMMETRIC))
            exported = export_cached_room(db, [SimpleNamespace(query="query", case_id="case")], {"case": []})
            self.assertEqual(exported, {"case": ["source\nquote 1"]})

class DraftFollowupsTest(unittest.TestCase):
    def test_blend_uses_source_ids_and_excludes_prior_evidence_in_both_lists(self):
        from examples.groupmem_dense_replay import draft_followups

        docs = np.eye(3, dtype=np.float32)
        q = np.array([[1., 0., 0.], [1., 0., 0.]], dtype=np.float32)
        d = np.array([[0., 0., 1.], [0., 0., 1.]], dtype=np.float32)
        active, inactive = draft_followups(["old", "b", "c"], docs, q, d,
                                          [{"old"}, {"old"}], [True, False], depth=2)
        self.assertEqual(active["question"], ["b", "c"])
        self.assertEqual(active["draft_blend"], ["c", "b"])
        self.assertEqual(inactive["draft_blend"], inactive["question"])
        self.assertNotIn("old", active["interleaved"])

    def test_constant_source_shift_is_an_unpenalized_intercept(self):
        from examples.groupmem_dense_replay import fit_query_projection

        query = np.eye(3, dtype=np.float32)
        delta = np.array([0.25, -0.1, 0.0], dtype=np.float32)
        weights, bias = fit_query_projection(query, query + delta)
        np.testing.assert_allclose(query + query @ weights + bias, query + delta, atol=1e-6)
        with self.assertRaises(ValueError):
            fit_query_projection(query, query, penalty=0.)
