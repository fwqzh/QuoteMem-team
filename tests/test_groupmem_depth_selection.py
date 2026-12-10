import unittest

from examples.groupmem_depth_selection import Candidate, MAX_EXCERPT, excerpt, pack, parse_selection
from examples.groupmem_updates import TranscriptIndex


class TestDepthSelection(unittest.TestCase):
    def test_only_unique_advertised_numeric_ids_are_opened(self):
        self.assertEqual(parse_selection('{"ids":[4,1]}', 4), (3, 0))
        self.assertEqual(parse_selection('{"ids":[]}', 4), ())
        for text in ('{"ids":[1,1]}', '{"ids":[0]}', '{"ids":[5]}', '{"ids":[true]}', '{"ids":["1"]}'):
            self.assertIsNone(parse_selection(text, 4))

    def test_excerpts_and_budget_are_bound_to_the_original(self):
        text = " ".join(["unrelated"] * 36) + " Coral validation moves to Wednesday."
        archive = TranscriptIndex({"Project": [{"msg_node": "Msg_1", "content": text,
                                                "timestamp": "2025-01-01T12:00:00", "author": "April",
                                                "role": "Engineer"}]})
        source = archive.by_node["Msg_1"]
        view = excerpt(source, "When is coral validation?", archive.term_weights)
        self.assertIn("Coral validation", view.quote)
        self.assertLessEqual(len(view.quote), MAX_EXCERPT)
        prefix = ["earlier evidence"]
        result = pack(prefix, [Candidate(source.node, view.start, view.end)], (0,), archive,
                      lambda parts: 3 * sum(map(len, parts)))
        self.assertEqual(result["context"][0], prefix[0])
        self.assertEqual(result["new_nodes"], ["Msg_1"])
        self.assertLessEqual(result["extra_tokens"], 1300)
