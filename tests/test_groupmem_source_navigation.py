import unittest

import numpy as np

from examples.groupmem_episode_index import EpisodeIndex
from examples.groupmem_scope_feedback import named_scopes, rank_feedback
from examples.groupmem_source_queries import searches


class SourceNavigationTest(unittest.TestCase):
    def test_project_and_phase_must_both_match(self):
        def source(node):
            return {"msg_node": node, "timestamp": "2026-12-01T12:00:00", "author": "Riley", "role": "QA",
                    "phase_name": "Rollout Validation", "content": "Check the rollback window."}

        archive = EpisodeIndex({"Search Workstream": [source("Msg_1")],
                                "Billing Workstream": [source("Msg_2")]}, declared=True)
        scopes = named_scopes(archive, "Who approves Billing Workstream's Rollout Validation?")
        self.assertEqual(scopes, {archive.membership["Msg_2"]})

    def test_candidates_keep_the_same_limit_and_exclude_read_sources(self):
        nodes = list("abcdefghi")
        vectors = np.eye(9, dtype=np.float32)
        ranks = rank_feedback(nodes, vectors, vectors[0], set("abcde"), {"a", "d"}, limit=4)
        for row in ranks.values():
            self.assertEqual(len(set(row)), 4)
            self.assertTrue({"a", "d"}.isdisjoint(row))
        self.assertEqual(ranks["global"][0], "b")

    def test_search_phrases_remain_bounded_and_keep_an_original_cue(self):
        reply = '{"searches":["We assigned the rollback owner [VALUE]", "Totally irrelevant words", 12]}'
        self.assertEqual(searches(reply, "Who is the rollback owner?"), ("We assigned the rollback owner",))

    def test_independent_batches_can_only_nominate_offered_originals(self):
        from examples.groupmem_deep_selection import batched_sources

        sources = {"a": "earlier", "b": "revision", "c": "another discussion"}
        candidates, finalists = batched_sources(
            sources, lambda i, block: {k: v for k, v in block.items() if k != "a"},
            lambda block: {"b": block["b"]}, batch_size=2,
        )
        self.assertEqual(list(candidates), ["b", "c"])
        self.assertEqual(finalists, {"b": "revision"})
        with self.assertRaises(ValueError):
            batched_sources(sources, lambda i, block: {"foreign": "never displayed"}, dict)

    def test_discussion_history_is_chronological_scoped_and_respects_cutoff(self):
        from examples.groupmem_discussion_index import DiscussionIndex

        def row(node, day):
            return {"msg_node": node, "timestamp": f"2026-12-{day:02d}T12:00:00", "author": "Riley",
                    "role": "QA", "phase_name": "Rollout Validation", "content": "Check rollback."}

        archive = EpisodeIndex({"Search Workstream": [row("Msg_1", 3), row("Msg_2", 1)],
                                "Billing Workstream": [row("Msg_3", 2)]}, declared=True)
        index = DiscussionIndex(archive, ["Msg_1", "Msg_2", "Msg_3"], np.eye(3))
        history = index.history("Msg_1")
        self.assertEqual([m.node for m in history], ["Msg_2", "Msg_1"])
        self.assertEqual(index.history("Msg_1", as_of=history[0].time), history[:1])

    def test_following_reply_keeps_the_authorized_scope_and_time(self):
        from examples.groupmem_discussion_index import DiscussionIndex

        def message(node, day, parent=None):
            return {"msg_node": node, "timestamp": f"2026-12-{day:02d}T12:00:00", "author": "Riley",
                    "role": "QA", "content": "Check rollback.", "reply_to": parent, "phase_name": "Rollout Validation"}

        archive = EpisodeIndex({"Search Workstream": [message("Msg_1", 1), message("Msg_2", 2, "Msg_1")],
                                "Billing Workstream": [message("Msg_3", 3, "Msg_1")]}, declared=True)
        index = DiscussionIndex(archive, ["Msg_1", "Msg_2", "Msg_3"], np.eye(3), target_size=1)
        history = index.history("Msg_1", follow_replies=True)
        self.assertEqual([m.node for m in history], ["Msg_1", "Msg_2"])
        self.assertEqual(index.history("Msg_1", as_of=history[0].time, follow_replies=True), history[:1])

    def test_timeline_uses_same_excerpt_ids_and_only_cites_a_real_reply_parent(self):
        from examples.groupmem_timeline_reader import make_rows, render, selected

        earlier = {"msg_node": "Msg_1", "timestamp": "2026-12-01T12:00:00", "author": "Riley",
                   "role": "QA", "phase_name": "Pilot", "content": "We agreed to keep the Friday rollout."}
        later = {**earlier, "msg_node": "Msg_2", "timestamp": "2026-12-03T12:00:00", "reply_to": "Msg_1",
                 "content": "Should we switch the Friday rollout to Monday instead?"}
        archive = EpisodeIndex({"Release": [earlier, later]}, declared=True)
        rows = make_rows(archive, ["Msg_2", "Msg_1"], {"rollout"})
        self.assertEqual(rows[0].parent, "Msg_1")
        self.assertIn("question or tentative wording", rows[0].cues)
        self.assertIn("change wording", rows[0].cues)
        self.assertNotIn("commitment wording", rows[0].cues)
        timeline = render(rows, timeline=True)
        flat = render(rows, timeline=False)
        self.assertLess(timeline.index("E2"), timeline.index("E1"))
        self.assertLess(flat.index("E1"), flat.index("E2"))
        self.assertEqual(selected('{"evidence":["E1","E1","E42"]}', rows), rows[:1])
