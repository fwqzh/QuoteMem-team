"""Compare the optimized selector against exhaustive authority filtering."""

from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from quotemem_team import semantic, team_evidence
from quotemem_team.store import Store, encode
from test_intake import RoomIntakeFixture


class HybridPageTest(RoomIntakeFixture, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.lead.post("rooms", {"room_id": "paging"})
        self.lead.post("rooms/paging/members", {"principal": "bob", "role": "member"})
        self.vector = semantic.VECTOR.pack(1.0, *([0.0] * 1023))
        self.query = semantic.Query(self.vector)
        with self.store.transaction(write=True) as db:
            self.writer = self.store.authenticate(db, "project", f"Bearer {self.lead.token}")
            self.reader = self.store.authenticate(db, "project", f"Bearer {self.dsh.token}")

    def publish(self, db, key, assertion, scope="room:paging", vector=None):
        evidence = self.store.evidence(db, self.writer, {"quote": assertion, "scope": scope, "source": key})
        revision = self.store.publish(db, self.writer, {"key": key, "scope": scope, "assertion": assertion,
                                                       **evidence})["revision_id"]
        if vector:
            db.execute("INSERT INTO room_memory_vectors(revision_id, workspace, room_id, vector, space) "
                       "VALUES (?, 'project', 'paging', ?, ?)", (revision, vector, self.query.space))
        return revision, evidence["evidence_id"]

    def select(self, db, query, budget, limit):
        return Store.select(db, self.reader, query, budget, max_items=limit, shared_only=True, room="paging",
                            semantic_query=self.query)

    def test_exact_order_with_ties_oversized_hits_and_unindexed_records(self):
        with self.store.transaction(write=True) as db:
            for i in range(40):
                self.publish(db, f"big-{i:02}", "rollback " + "x" * 1200, vector=self.vector)
            for i in range(24):
                self.publish(db, f"release-{i:02}", "Friday rollout" if i % 2 else "rollback approved",
                             vector=self.vector if i % 3 else None)
            for query in ("rollback", "Friday release", "unseen"):
                for budget, limit in ((2, 1), (950, 1), (4500, 6), (65536, None)):
                    with self.subTest(query=query, budget=budget, limit=limit):
                        with patch.object(semantic, "ranked_room_ids", return_value=[]):
                            reference = self.select(db, query, budget, limit)
                        with patch.object(semantic, "combined_order", side_effect=AssertionError("full scan")):
                            actual = self.select(db, query, budget, limit)
                        self.assertEqual(encode(actual), encode(reference))
                        self.assertLessEqual(len(encode(actual).encode()), budget)
                        if query == "rollback" and budget == 950:
                            self.assertEqual(actual[0]["key"], "release-02")

    def test_model_sees_only_visible_heads_and_refresh_excludes_withdrawal(self):
        with self.store.transaction(write=True) as db:
            public = [self.publish(db, f"r{i:02}", f"release {i}", vector=self.vector) for i in range(20)]
            # A stale or misplaced projection must not give the model access.
            self.publish(db, "hidden", "private text", scope="private", vector=self.vector)
        model = Mock()
        model.score.side_effect = lambda query, texts: list(range(len(texts)))
        with patch.object(team_evidence, "configured_model", return_value=model):
            with self.store.transaction(write=True) as db:
                view = self.store.build(db, self.reader, {"query": "plan", "room_id": "paging",
                                        "max_items": 3, "shared_only": True}, semantic_query=self.query)
                self.assertEqual([row["key"] for row in view["items"]], ["r00", "r15", "r01"])
                self.assertEqual(len(model.score.call_args.args[1]), team_evidence.ROOM_LIMIT)
                self.assertNotIn("private text", str(model.score.call_args))
                self.store.withdraw(db, self.writer, public[15][1])
            with self.store.transaction(write=True) as db:
                patch_data = self.store.check(db, self.reader, view["context_id"], {"generation": 1}, refresh=True)
                self.assertEqual(patch_data["remove"], [public[15][0]])
                self.assertNotIn("release 15", str(model.score.call_args))
                self.assertNotIn("private text", str(model.score.call_args))
                self.assertEqual(model.score.call_count, 2)

    def test_inference_error_keeps_hybrid_order_without_logging_sources(self):
        with self.store.transaction(write=True) as db:
            for i in range(4):
                self.publish(db, f"r{i}", f"release {i}", vector=self.vector)
            reference = self.select(db, "plan", 4096, 3)
            model = Mock()
            model.score.side_effect = RuntimeError("untrusted sensitive text")
            with patch.object(team_evidence, "configured_model", return_value=model):
                with self.assertLogs("quotemem_team.store", level="WARNING") as logs:
                    self.assertEqual(self.select(db, "plan", 4096, 3), reference)
            self.assertNotIn("sensitive", str(logs.output))


class EvidencePolicyTest(unittest.TestCase):
    def test_full_topic_keeps_original_supplement_unless_explicitly_enabled(self):
        import numpy as np
        from examples.groupmem_episode_index import EpisodeIndex
        from examples.groupmem_minilm_full import OriginalSupplement

        def source(i):
            return {"msg_node": f"Msg_{i}", "timestamp": "2025-07-01T12:00:00", "content": "rollback",
                    "author": "Ana", "role": "Engineer", "topic": "release", "phase_name": "review"}

        archive = EpisodeIndex({"ops": [source(i) for i in range(1, 101)], "build": [source(101)]},
                               declared=True)
        topic = {f"Msg_{i}" for i in range(1, 101)}

        def score(question, passages):
            return [float("Msg_101]" in p) for p in passages]

        def run(**kwargs):
            selector = OriginalSupplement(archive, score, **kwargs)
            values = np.zeros(len(selector.nodes))
            values[selector.positions["Msg_101"]] = 1
            with patch.object(selector.route, "pools", return_value=((), topic, ())):
                return selector.packet("rollback", [], [], values, lambda ps: 100 * len(ps))["new_nodes"]

        baseline = run()
        self.assertEqual(baseline, sorted(topic)[:10])
        changed = run(team_sources=True)
        self.assertEqual(changed[:2], [baseline[0], "Msg_101"])
        self.assertEqual(len(set(changed)), 10)

    def test_role_guidance_is_scoped_and_never_answers_for_the_reader(self):
        for text, tag in (("Who was assigned to review?", "responsibility"), ("谁负责上线", "responsibility"),
                          ("What did Ana believe?", "position"), ("What is the current plan?", "change")):
            self.assertEqual(team_evidence.intent(text), tag)
            self.assertTrue(team_evidence.reader_prompt("Read.", text).startswith("Read."))
        self.assertEqual(team_evidence.reader_prompt("Read.", "When is the event?"), "Read.")

    def test_reranking_keeps_anchor_and_identity(self):
        self.assertEqual(team_evidence.interleave(["a", "b", "c", "d"], [1, 2, 0, 4]), ["a", "d", "b", "c"])
        with self.assertRaises(ValueError):
            team_evidence.interleave(["a"], [float("nan")])
        with self.assertRaises(ValueError):
            team_evidence.interleave(["a"], [])

    def test_outside_lane_needs_shared_terms_and_stays_bounded(self):
        from examples.groupmem_team_evidence import source_bank

        topic = list(range(100))
        nearest = list(range(100, 200))
        transcript = SimpleNamespace(term_weights={"freight": 3}, by_node={
            node: SimpleNamespace(words={"freight"} if node > 110 else {"unrelated"}) for node in nearest})
        bank = source_bank(topic, nearest, set(topic), transcript, "the freight", 100)
        self.assertEqual(bank, topic[:80] + list(range(111, 131)))
        self.assertEqual(source_bank(topic, nearest, set(topic), transcript, "other", 100), topic)

    def test_distinct_speakers_and_phases_survive_compaction(self):
        from examples.groupmem_team_evidence import compact_prefix

        def resolve(passages):
            return [{"node": node, "body": "approved"} for node in mapping[passages[0]]]

        a = "[ops / A]\napproved\nConversation phase: release"
        b = "[ops / B]\napproved\nConversation phase: release"
        c = "[ops / C]\napproved\nConversation phase: follow-up"
        mapping = {"window": ["A", "B", "C"], "other": ["X"], "third": ["Y"],
                   a: ["A"], b: ["B"], c: ["C"], "[ops / D]\napproved": ["D"]}
        prefix = list(mapping)
        self.assertEqual(compact_prefix(prefix, SimpleNamespace(packets=resolve)),
                         [*prefix[:3], a, c, prefix[-1]])
