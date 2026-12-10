import unittest

from examples.groupmem_episode_index import EpisodeIndex
from examples.groupmem_scope_residual import ScopeResidual, remove_titles


def row(node, phase, topic, text):
    return {
        "msg_node": node, "content": text, "phase_name": phase, "topic": topic,
        "author": "User_1", "role": "Analyst", "timestamp": "2025-01-01T00:00:00",
    }


class ScopeResidualTests(unittest.TestCase):
    def test_longest_scope_label_does_not_mask_subject(self):
        question = "In the Quarterly Revenue Forecast Review, who approves the margin change?"
        residual, removed = remove_titles(question, ["revenue forecast", "quarterly revenue forecast review"])
        self.assertEqual(removed, ("quarterly revenue forecast review",))
        self.assertIn("approves the margin change", residual)
        self.assertNotIn("Revenue Forecast", residual)

    def test_shallow_query_or_no_label_preserves_original_text(self):
        question = "Where is the Quarterly Revenue Forecast?"
        self.assertEqual(remove_titles(question, ["quarterly revenue forecast"]), (question, ()))
        no_label = "Who verifies  the invoice batches?"
        self.assertEqual(remove_titles(no_label, ["quarterly revenue forecast"]), (no_label, ()))

    def test_ampersand_alias_uses_the_archive_normalization(self):
        text = "For Payments & Settlement Rules, who approves reconciliation exceptions?"
        residual, removed = remove_titles(text, ["payments and settlement rules"])
        self.assertEqual(removed, ("payments and settlement rules",))
        self.assertIn("reconciliation exceptions", residual)

    def test_explicit_phase_opens_its_topic_without_reusing_visible_sources(self):
        archive = EpisodeIndex({
            "Reporting": [
                row("R1", "Quarterly Revenue Forecast Review", "Forecast Validation", "Draft revenue cut."),
                row("R2", "QA Signoff", "Forecast Validation", "Finance approves margin changes."),
            ],
            "Payments": [row("P1", "Treasury Close", "Settlement", "Review exception ledger.")],
        }, declared=True)
        resolver = ScopeResidual(archive)
        queries = resolver.queries("Who approves margin changes during Quarterly Revenue Forecast Review?",
                                   ["P1"], ["R1"], {"R1"})
        self.assertEqual(queries[0].key, ("Reporting", "Forecast Validation"))
        self.assertEqual(queries[0].nodes, ("R2",))
        self.assertIn("margin changes", queries[0].question)
        self.assertEqual(queries[1].removed, ())


if __name__ == "__main__":
    unittest.main()
