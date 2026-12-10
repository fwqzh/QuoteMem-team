import unittest

from examples.groupmem_episode_index import EpisodeIndex
from examples.groupmem_evidence_budget import EvidenceBudget, Option
from examples.groupmem_source_spans import SourceSpan


def message(number, text):
    return {"msg_node": f"Msg_{number}", "timestamp": f"2025-01-01T{number:02}:00:00",
            "author": "Sam", "role": "Engineer", "content": text}


class TestEvidenceBudget(unittest.TestCase):
    def test_balanced_packing_uses_a_missing_relation_at_the_same_budget(self):
        archive = EpisodeIndex({
            "Rollout": [message(1, "Coral validation needs approval."), message(2, "Indigo routing remains active.")],
        })
        count = lambda values: sum(len(value.split()) for value in values)
        first = archive.transcript.by_node["Msg_1"]
        second = archive.transcript.by_node["Msg_2"]
        chooser = EvidenceBudget(archive, "Who approves coral validation and indigo routing?", "Sam",
                                 ["Coral validation needs approval."], count)
        a = SourceSpan(first, 0, len(first.text))
        b = SourceSpan(second, 0, len(second.text))
        missing = tuple(1 if index == 1 else prior for index, prior in enumerate(chooser.coverage))
        chooser.coverage = tuple(0 if index == 1 else prior for index, prior in enumerate(chooser.coverage))
        one = Option(a, 1, 1.0, chooser.coverage, count([a.render()]), a.render())
        two = Option(b, 2, 0.9, missing, count([b.render()]), b.render())
        prefix = ["Initial evidence."]
        cap = max(one.size, two.size)
        relevance = chooser.pack(prefix, (one, two), cap, balanced=False)
        coverage = chooser.pack(prefix, (one, two), cap, balanced=True)
        self.assertEqual(relevance["new_nodes"], [first.node])
        self.assertEqual(coverage["new_nodes"], [second.node])
        self.assertEqual(coverage["context"][:len(prefix)], prefix)
        self.assertLessEqual(coverage["extra_tokens"], cap)

    def test_options_preserve_exact_offsets_and_emit_each_message_once(self):
        archive = EpisodeIndex({"Rollout": [message(1, "Coral validation starts today. It should finish by Monday.")]})
        count = lambda values: sum(len(value.split()) for value in values)
        chooser = EvidenceBudget(archive, "What is the deadline for coral validation?", "Sam", (), count)
        possibilities = chooser.options(("Msg_1",))
        self.assertTrue(possibilities)
        for item in possibilities:
            span = item.excerpt
            self.assertIn(span.quote, span.message.text)
            self.assertEqual(item.text, span.render())
        self.assertEqual(chooser.pack([], possibilities, 160, balanced=True)["new_nodes"], ["Msg_1"])
