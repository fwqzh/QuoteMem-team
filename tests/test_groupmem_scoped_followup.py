import unittest

from examples.groupmem_episode_index import EpisodeIndex
from examples.groupmem_scoped_followup import ScopedFollowups


def message(node, day, text, *, phase="Atlas Rollout", reply=None):
    return {"msg_node": node, "timestamp": f"2026-12-{day:02d}T10:00:00", "content": text,
            "author": "Ravi", "role": "engineer", "phase_name": phase, "reply_to": reply}


class ScopedFollowupsTest(unittest.TestCase):
    def test_followup_keeps_the_missing_fact_and_reply_scope(self):
        episodes = EpisodeIndex({"release": [
            message("anchor", 1, "Velox handoff now covers the Atlas rollout."),
            message("neighbor", 2, "The handoff discussion continues with the rollout group."),
            message("reply", 4, "Velox review approval comes from the release manager.", reply="anchor"),
            message("second", 6, "The manager signed off after verification.", reply="reply"),
            message("wrong", 7, "Velox review approval is with the data team.", phase="Other", reply="anchor"),
        ]}, declared=True)

        left, right = ScopedFollowups(episodes).rank(
            "Who gives approval for the Velox handoff in Atlas Rollout?", "Ravi", ["anchor"], {"anchor"})

        self.assertEqual({item.node for item in left}, {"neighbor", "reply", "second"})
        self.assertEqual({item.node for item in left}, {item.node for item in right})
        self.assertEqual((right[0].node, right[0].anchor, right[0].path), ("reply", "anchor", "reply"))
        self.assertIn("approval", right[0].missing_terms)
        self.assertEqual(next(item.path for item in right if item.node == "second"), "reply")

    def test_already_visible_sources_stay_out_and_unopened_anchors_are_rejected(self):
        episodes = EpisodeIndex({"release": [message("a", 1, "Atlas rollout approval."),
                                               message("b", 2, "Approval logged on Friday.", reply="a")]},
                                declared=True)
        route = ScopedFollowups(episodes)
        self.assertEqual(route.rank("When is Atlas approval?", "Ravi", ["a"], set()), ([], []))
        self.assertEqual(route.rank("When is Atlas approval?", "Ravi", ["a"], {"a", "b"}), ([], []))
