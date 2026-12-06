from datetime import datetime, timezone
import unittest

from examples.groupmem_compact_previews import CompactPreviews
from examples.groupmem_source_previews import Preview, selection_prompt
from examples.groupmem_source_spans import SourceSpan
from examples.groupmem_updates import Message


def entry(identifier, text, *, channel="Release", role="Reviewer", phase="Evidence"):
    source = Message(identifier, channel, "2026-08-01T09:00:00Z", datetime(2026, 8, 1, 9, tzinfo=timezone.utc),
                     "User_1", role, None, text, frozenset(), False, True, False)
    return Preview(SourceSpan(source, 0, len(text)), phase)


class CompactPreviewsTest(unittest.TestCase):
    def test_metadata_is_reused_and_payload_keeps_actual_role(self):
        layout = CompactPreviews()
        for preview in (entry("Msg_1", "first original"), entry("Msg_2", "second original"),
                        entry("Msg_3", "other role", role="Maintainer")):
            layout.add(preview)
        report = layout.render()
        self.assertEqual(report.count("S1 | Release | Evidence"), 1)
        self.assertEqual(report.count("P1 | User_1 | Reviewer"), 1)
        self.assertIn("P2 | User_1 | Maintainer", report)
        self.assertIn("S1 | P2 | other role", report)

    def test_supplement_never_displaces_previous_entries(self):
        first = entry("Msg_1", "first original")
        second = entry("Msg_2", "second original")
        layout = CompactPreviews()
        layout.add(first)
        limit = len(layout.render()) + 72
        additions = layout.supplemental([first, second, entry("Msg_3", "x" * 600)], len, limit)
        self.assertEqual(additions, [second])
        self.assertEqual(layout.entries, [first, second])
        self.assertLessEqual(len(layout.render()), limit)

    def test_selector_accepts_a_compact_deck_while_preserving_its_default(self):
        previews = [entry("Msg_1", "first original"), entry("Msg_2", "second original")]
        standard = selection_prompt("What happened?", "User_1", previews)
        compact = selection_prompt("What happened?", "User_1", previews, compact=True)
        self.assertTrue(standard.endswith("\n".join(preview.render() for preview in previews)))
        self.assertEqual(compact.count("S1 | Release | Evidence"), 1)
        self.assertEqual(compact.count("P1 | User_1 | Reviewer"), 1)
        self.assertIn("S1 | P1 | first original", compact)
        self.assertIn("S1 | P1 | second original", compact)
