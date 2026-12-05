import unittest
from unittest.mock import patch

from examples.groupmem_episode_evidence import batches, collect_episode_evidence, source_block
from examples.groupmem_updates import TranscriptIndex


def row(node, content):
    return {"msg_node": node, "timestamp": "2026-12-05T10:00:00", "content": content, "reply_to": None,
            "author": "Dara", "role": "reviewer"}


class EpisodeEvidenceTest(unittest.TestCase):
    def setUp(self):
        self.index = TranscriptIndex({"changes": [row("one", "Monday was proposed."),
                                                   row("two", "Confirmed for Wednesday.")]})

    def test_batches_bound_amount_of_original_text(self):
        groups = [[item] for item in self.index.by_node.values()]
        result = batches(groups, len, budget=115)
        self.assertEqual([[item["id"] for item in part] for part in result], [["one"], ["two"]])
        self.assertTrue(all(len("\n\n".join(map(source_block, part))) <= 115 for part in result))

    def test_collector_maps_and_combines_only_visible_source_ids(self):
        first, second = (self.index.by_node[node] for node in ("one", "two"))
        initial = ["A scheduling discussion took place."]
        responses = {"episode_1": '{"ids":["two","unknown"]}', "episode_reduce": '{"ids":["two","one"]}'}

        def call(stage, system, request):
            return responses[stage]

        with patch("examples.groupmem_episode_evidence.segment_sources", return_value=[[first, second]]):
            passages, stats = collect_episode_evidence(self.index, "When is rollout?", "Dara", initial,
                                                       call, len, lambda values: len("\n\n".join(values)))
        self.assertEqual(passages, [*initial, second.render()])
        self.assertEqual(stats["kept_ids"], ["two"])
