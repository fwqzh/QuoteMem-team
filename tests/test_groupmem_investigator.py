import unittest
from unittest.mock import patch

from examples.groupmem_investigator import Search, compact, investigate, parse_plan, search_sources
from examples.groupmem_updates import TranscriptIndex


def message(node, date, text, reply=None):
    return {"msg_node": node, "timestamp": date, "content": text, "reply_to": reply,
            "author": "Rowan", "role": "project lead"}


class InvestigationTest(unittest.TestCase):
    def setUp(self):
        self.index = TranscriptIndex({
            "migration": [message("old", "2026-12-05T09:00:00", "Proposal is to use Monday for the rollout."),
                          message("discussion", "2026-12-05T10:00:00", "Operations needs to choose a rollout day."),
                          message("change", "2026-12-05T11:00:00", "Approved: we will use Wednesday for the rollout.", "discussion")],
            "inventory": [message("elsewhere", "2026-12-05T12:00:00", "Approved: rollout on Thursday.")],
        })

    def test_directional_lookup_finds_confirmed_reply_in_anchor_discussion(self):
        with patch.object(self.index, "scores") as global_scores:
            found = search_sources(self.index, Search("rollout", "discussion", "after"), {"discussion"})
            global_scores.assert_not_called()
        self.assertEqual([item.node for item in found], ["change"])

    def test_rejects_unlisted_source_anchors_and_bad_search_fields(self):
        supplied = [{"id": "discussion"}]
        self.assertIsNone(parse_plan('{"keep":[],"searches":[{"query":"rollout","anchor":"unknown"}]}', supplied))
        self.assertIsNone(parse_plan('{"keep":["unknown"],"searches":[]}', supplied))
        self.assertIsNone(parse_plan('{"keep":[],"searches":[{"query":[],"anchor":"discussion"}]}', supplied))

    def test_keeps_visible_parts_of_a_plan_and_accepts_initial_passage_anchors(self):
        plan = parse_plan('{"keep":["candidate","guessed","initial"],"searches":['
                          '{"query":"rollout","anchor":"initial","direction":"after"},'
                          '{"query":"unseen","anchor":"guessed"}]}',
                          [{"id": "candidate"}], initial_anchors={"initial"})
        self.assertEqual(plan, ([Search("rollout", "initial", "after")], ["candidate"]))

    def test_investigation_reads_original_quotes_for_validated_ids(self):
        initial = ["A previous meeting discussed a migration schedule."]
        responses = iter(['{"keep":["discussion"],"searches":[{"query":"rollout","anchor":"discussion",'
                          '"direction":"after"}]}', '{"ids":["change","made-up-id"]}'])
        calls = []

        def call(stage, system, request):
            calls.append((stage, request))
            return next(responses)

        with patch("examples.groupmem_investigator.bridge_candidates", return_value=[self.index.by_node["discussion"]]):
            quotes, stats = investigate(self.index, "When is the migration rollout?", "Rowan", initial, call, len)
        self.assertEqual([stage for stage, _ in calls], ["plan", "select"])
        self.assertNotIn("Thursday", calls[-1][1])
        self.assertEqual(quotes, [self.index.by_node["change"].render()])
        self.assertEqual(stats["new_sources"], 1)

    def test_reader_keeps_initial_sources_when_a_new_quote_does_not_fit(self):
        result = compact(["first"], ["an oversized second quote", "short"], lambda parts: len("\n".join(parts)), 11)
        self.assertEqual(result, ["first", "short"])
