import unittest

from examples.groupmem_episode_index import EpisodeIndex
from examples.groupmem_window_reader import compact_context, parse_findings, window_sources


def message(node, text):
    return {"msg_node": node, "timestamp": "2026-12-01T12:00:00", "author": "Aria",
            "role": "engineer", "content": text, "phase_name": "Risk Review"}


def count(passages):
    return len(" ".join(passages).split())


class WindowReaderTest(unittest.TestCase):
    def test_both_window_and_aggregate_caps_bound_intact_originals(self):
        archive = EpisodeIndex({"Release": [
            message(str(n), "The contract has seven requirements.") for n in range(9)
        ]}, declared=True)
        unit = count([archive.render(archive.transcript.by_node["0"])])
        windows = window_sources(archive, ["0", "1", "1", "2", "3", "4"], count, width=2 * unit, limit=3 * unit)
        flat = [node for group in windows for node, _, _ in group]
        self.assertEqual(flat, ["0", "1", "2"])
        self.assertTrue(all(count([doc for _, _, doc in group]) <= 2 * unit for group in windows))

    def test_source_presence_and_literal_body_quote_are_required(self):
        bank = [("a", "The west cluster is frozen.", "[a] The west cluster is frozen.")]
        response = '{"findings":[{"id":"b","quote":"The west cluster"},' \
                   '{"id":"a","quote":"[a] The west cluster"},{"id":"a","quote":"cluster is frozen"}]}'
        self.assertEqual(parse_findings(response, bank), [("a", "cluster is frozen")])
        self.assertIsNone(parse_findings("{}", bank))

    def test_compact_reader_keeps_prefix_and_round_robins_windows(self):
        prefix = ["Previously visible evidence"]
        windows = [[("a", "First original", "First original"), ("b", "Second original", "Second original")],
                   [("c", "Third original", "Third original")]]
        findings = [[("a", "First original"), ("b", "Second original")], [("c", "Third original")]]
        packet = compact_context(prefix, windows, findings, count)
        self.assertEqual(packet["new_nodes"], ["a", "c", "b"])
        self.assertEqual(packet["context"][:1], prefix)
