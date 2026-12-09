import unittest

from examples.groupmem_episode_index import EpisodeIndex
from examples.groupmem_followup_pack import Excerpt, evidence_deck, render
from examples.groupmem_source_spans import spans


def message(node, text):
    return {"msg_node": node, "timestamp": "2026-12-08T10:00:00", "content": text,
            "author": "Ravi", "role": "engineer", "phase_name": "Atlas Rollout"}


class FollowupPackTest(unittest.TestCase):
    def setUp(self):
        self.archive = EpisodeIndex({"release": [
            message("Msg_1", "The Atlas rollout still requires manifest approval. The cutoff is Friday before the weekly review."),
            message("Msg_2", "Atlas manifest approval comes from the release manager."),
        ]}, declared=True)

    def test_distinct_sources_fit_before_an_earlier_excerpt_is_extended(self):
        question = "When is the Atlas rollout manifest approval cutoff?"
        only = evidence_deck(self.archive, ["Msg_1", "Msg_2"], question, len, 10_000)
        self.assertIn("The cutoff is Friday", only[0].span.quote)
        first = spans(self.archive.transcript.by_node["Msg_1"])[0]
        compressed = len(render([Excerpt(first, only[0].phase), only[1]]))
        packed = evidence_deck(self.archive, ["Msg_1", "Msg_2", "Msg_2"], question, len, compressed)
        self.assertEqual([entry.span.message.node for entry in packed], ["Msg_1", "Msg_2"])
        text = render(packed)
        self.assertLessEqual(len(text), compressed)
        self.assertEqual(text.count("release | Atlas Rollout"), 1)
        self.assertIn("2026-12-08T10:00:00 / Ravi (engineer)", text)
        for entry in packed:
            span = entry.span
            self.assertEqual(span.quote, self.archive.transcript.by_node[span.message.node].text[span.start:span.end])

    def test_oversized_scope_and_quote_do_not_leak_into_output(self):
        excerpts = evidence_deck(self.archive, ["Msg_1"], "When is the cutoff?", len, 8)
        self.assertEqual(render(excerpts), "")
