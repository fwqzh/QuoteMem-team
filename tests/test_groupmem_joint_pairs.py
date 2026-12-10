import unittest

from examples.groupmem_episode_index import EpisodeIndex
from examples.groupmem_joint_pairs import Pair, SourcePairs, pack, priority


def source(node, author, text, parent=None):
    return {"msg_node": node, "timestamp": f"2026-12-01T12:0{node}:00", "author": author,
            "role": "engineer", "content": text, "reply_to": parent, "phase_name": "Client Migration"}


class JointPairsTest(unittest.TestCase):
    def test_reply_to_seen_author_expands_the_common_bank_without_redelivery(self):
        archive = EpisodeIndex({"Client": [
            source("1", "Ana", "Retry replay reuses the submission key."),
            source("2", "Bo", "The retry regression adds the ordering assertion.", "1"),
            source("3", "Cal", "The approval also requires duplicate submissions.", "2"),
        ]}, declared=True)
        router = SourcePairs(archive)
        bank, pairs = router.candidates("What changed in retry replay and duplicate submissions?", ["1", "2"], {"1"})
        self.assertEqual(set(bank), {"2", "3"})
        self.assertEqual(pairs, (Pair("2", "3", "reply"),))
        excerpts = router.snippets("retry assertion", bank)
        for span in excerpts.values():
            self.assertIn(span.quote, span.message.text)

    def test_joint_model_can_change_order_from_endpoint_ranks(self):
        archive = EpisodeIndex({"Client": [source("1", "Ana", "Retry reuses the key."),
                                            source("2", "Bo", "Retry replay adds the guard.", "1"),
                                            source("3", "Cal", "The guard distinguishes replay.", "2")]},
                               declared=True)
        router = SourcePairs(archive)
        bank = ["1", "2", "3"]
        pairs = [Pair("1", "2", "reply"), Pair("2", "3", "reply")]

        def score(_, passages):
            return [3, 2, 1] if len(passages) == 3 else [0, 0, 5, 5]

        flat, independent, joint = priority("Which retry guard was added?", bank, pairs,
                                            router.snippets("retry guard", bank), score)
        self.assertEqual(flat, bank)
        self.assertEqual(independent, pairs)
        self.assertEqual(joint, pairs[::-1])
        result, accepted = pack(["Baseline source"], flat, joint, archive,
                                lambda passages: len(" ".join(passages).split()))
        self.assertEqual(accepted[0], joint[0])
        self.assertEqual(result["new_nodes"][:2], ["2", "3"])
        self.assertEqual(result["context"][0], "Baseline source")

    def test_common_reference_no_longer_connects_unrelated_discussions(self):
        text = "The retry policy is tracked in https://workspace.local/project/spec"
        archive = EpisodeIndex({"A": [source("1", "Ana", text)],
                                "B": [source("2", "Bo", text)],
                                "C": [source("3", "Cal", text)]}, declared=True)
        question = "Which retry policy applies here?"
        raw = SourcePairs(archive, max_reference_mentions=0)
        limited = SourcePairs(archive, max_reference_mentions=2)
        _, original = raw.candidates(question, ["1", "2", "3"], set())
        _, filtered = limited.candidates(question, ["1", "2", "3"], set())
        self.assertEqual(len(original), 3)
        self.assertEqual(filtered, ())
