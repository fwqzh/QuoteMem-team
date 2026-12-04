import unittest

from examples.groupmem_bridges import bridge_candidates, fit_evidence, parse_selection, selected_quotes, selector_request
from examples.groupmem_drilldown import append_evidence, parse_plan, segments, windows
from examples.groupmem_updates import TranscriptIndex


def row(node, content, reply_to=None):
    return {"msg_node": node, "timestamp": "2026-10-02T12:00:00", "author": "Mara",
            "role": "coordinator", "content": content, "reply_to": reply_to}


class BridgeEvidenceTest(unittest.TestCase):
    def test_sparse_anchor_links_novel_cross_channel_and_reply_evidence(self):
        index = TranscriptIndex({
            "build": [row("anchor", "The inventory migration handoff is tracked under Linden."),
                      row("follow", "The exceptional rollback has a different sign-off.", "anchor")],
            "operations": [row("support", "Linden is owned by the regional controls lead.")],
        })
        prior = ["build / anchor / anchor\nThe inventory migration handoff is tracked under Linden."]
        candidates = bridge_candidates(index, "Who owns the inventory migration handoff?", prior)
        self.assertEqual({item.node for item in candidates}, {"follow", "support"})
        self.assertTrue(any(item.render().endswith("regional controls lead.") for item in candidates))

    def test_model_selection_can_only_quote_listed_sources(self):
        candidates = [{"id": "m1", "quote": "source one"}, {"id": "m2", "quote": "source two"}]
        self.assertEqual(selected_quotes(candidates, ["m2", "m1", "m2"]), ["source two", "source one"])
        self.assertEqual(selected_quotes(candidates, ["m1", "unknown"]), [])
        self.assertEqual(selected_quotes(candidates, "m1"), [])
        self.assertEqual(selected_quotes(candidates, ["m1"] * 5), [])

    def test_selector_skips_large_candidates_and_validates_against_what_was_sent(self):
        candidates = [{"id": "m1", "quote": "too long " * 20}, {"id": "m2", "quote": "source two"}]
        _, prompt, sent = selector_request("Who confirmed?", "Mara", ["first match"], candidates, len,
                                           candidate_tokens=40)
        self.assertNotIn("Candidate ID = m1", prompt)
        self.assertIn("Candidate ID = m2", prompt)
        self.assertEqual(selected_quotes(sent, parse_selection('```json\n{"ids": ["m2"]}\n```')),
                         ["source two"])
        self.assertEqual(selected_quotes(sent, parse_selection('{"ids": ["m1"]}')), [])

    def test_reader_token_limit_trims_whole_quotes_and_preserves_valid_baseline(self):
        def length(passages):
            return len("\n\n".join(passages))

        self.assertEqual(fit_evidence(["long quote"], ["new", "passage"], length), ["new"])
        self.assertEqual(fit_evidence(["short"], ["unfit quote"], length), ["short"])

    def test_follow_up_reads_source_windows_even_when_only_an_alias_matches(self):
        index = TranscriptIndex({
            "build": [row("anchor", "The inventory migration handoff is tracked under Linden.")],
            "operations": [row("alias", "Linden exception has cleared the review."),
                           row("owner", "Karin gives the last sign-off.", "alias")],
        })
        initial = ["build / anchor / anchor\nThe inventory migration handoff is tracked under Linden."]
        question = "Who can approve the inventory migration handoff?"
        self.assertEqual(windows(index, question, initial), [])
        found = windows(index, question, initial, followups=["Linden exception"])
        self.assertEqual(len(found), 1)
        self.assertIn("/ alias]\nLinden exception has cleared the review.", found[0])
        self.assertIn("/ owner]\nKarin gives the last sign-off.", found[0])

    def test_search_plan_is_bounded_and_deduplicated(self):
        self.assertEqual(parse_plan('```json\n{"queries": ["project Linden", "Linden project"]}\n```'),
                         ["project Linden"])
        self.assertEqual(parse_plan('{"queries": []}'), [])
        self.assertIsNone(parse_plan('{"queries": "project Linden"}'))
        self.assertIsNone(parse_plan('{"queries": [{"command": "Linden"}]}'))
        self.assertIsNone(parse_plan('{"queries": ["a", "b", "c", "d"]}'))

    def test_wide_slices_keep_channel_days_and_source_quotations_intact(self):
        index = TranscriptIndex({
            "inventory": [row("anchor", "The inventory migration handoff moved to Linden."),
                          row("follow", "Karin approved the release."),
                          {**row("next", "Release for the next inventory migration handoff."),
                           "timestamp": "2026-10-03T12:00:00"}],
        })
        found = segments(index, "Who approved the inventory migration handoff?", [])
        self.assertEqual(len(found), 2)
        self.assertIn("Karin approved the release.", found[0])
        self.assertNotIn("/ next]", found[0])
        self.assertIn("/ next]", found[1])

    def test_window_budget_keeps_initial_evidence_and_skips_oversized_windows(self):
        output = append_evidence(["base"], ["oversized source", "new"], lambda parts: len("\n\n".join(parts)), 9)
        self.assertEqual(output, ["base", "new"])
