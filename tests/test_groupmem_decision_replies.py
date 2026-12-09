from datetime import datetime
import json
import unittest

from examples.groupmem_decision_replies import DecisionReplies, assess, reply_cue
from examples.groupmem_episode_index import EpisodeIndex


def original(node, day, text, *, parent=None, author="alice", phase="Review"):
    return {"msg_node": node, "timestamp": f"2025-01-{day:02d}T00:00:00", "content": text,
            "reply_to": parent, "author": author, "role": "reviewer", "phase_name": phase}


class DecisionRepliesTests(unittest.TestCase):
    def setUp(self):
        rows = [
            original("a", 1, "Should the replay deadline be January 15?"),
            original("b", 3, "Agreed — keep the replay deadline.", parent="a", author="bob"),
            original("wrong-phase", 4, "Agreed on the replay deadline.", parent="a", author="bob", phase="Rollout"),
            original("reverse-time", 2, "Agreed on the replay deadline.", parent="b"),
            original("same-author", 4, "Agreed on the replay deadline.", parent="a"),
        ]
        self.archive = EpisodeIndex({"platform": rows}, declared=True)
        self.index = DecisionReplies(self.archive)
        self.scope = self.archive.membership["a"]

    def test_links_only_same_scope_earlier_sources_from_other_speakers(self):
        result = self.index.rank("What is the replay deadline?", {"b": 0.8}, [self.scope], set(), set())
        self.assertEqual([(p.earlier, p.later) for p in result], [("a", "b")])
        self.assertEqual(self.index.rank("What is the replay deadline?", {}, [self.scope], set(), set(),
                                        as_of=datetime(2025, 1, 2)), [])

    def test_incomplete_pair_is_skipped_unless_other_original_is_already_visible(self):
        result = self.index.rank("What is the replay deadline?", {"b": 0.8}, [self.scope], {"a"}, set())
        self.assertEqual(self.index.evidence(result, set(), len, budget=1), ([], []))
        blocks, ids = self.index.evidence(result, {"a"}, len, budget=1)
        self.assertEqual(ids, ["b"])
        self.assertIn("Agreed — keep the replay deadline.", blocks[0])

    def test_tentative_and_conditional_wording_is_never_labeled_as_a_settled_decision(self):
        self.assertEqual(reply_cue("Agreed, if the owner approves."), "conditional agreement wording")
        self.assertEqual(reply_cue("Agreed? We still need a decision."), "")
        self.assertEqual(reply_cue("We would rather switch to the second option."), "")

    def test_a_reply_can_adopt_a_value_given_only_in_its_parent(self):
        pair, = self.index.by_scope[self.scope]
        draft = {"kind": "adopt", "subject": "replay deadline", "value": "January 15", "previous": "",
                 "witness": "Agreed — keep the replay deadline."}
        result = assess(self.archive, pair, json.dumps(draft))
        self.assertEqual(result.value, "January 15")
        self.assertEqual(result.witness, (0, len(draft["witness"])))
        self.assertIsNone(assess(self.archive, pair, json.dumps({**draft, "value": "January 16"})))
