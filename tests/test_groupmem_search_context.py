import unittest

from examples.groupmem_evidence_inquiry import ArchiveCatalog
from examples.groupmem_search_context import MatchWindows, match_context


def source(node, day, text, phase):
    return {"msg_node": node, "timestamp": f"2026-01-{day:02d}T00:00:00", "content": text,
            "author": "owner", "role": "engineer", "phase_name": phase}


class MatchContextTests(unittest.TestCase):
    def setUp(self):
        self.archive = ArchiveCatalog({
            "Release": [source("first", 1, "The deadline was proposed for Friday.", "Design"),
                        source("other-phase", 2, "The adjacent phase uses a different artifact.", "Pilot"),
                        source("match", 3, "Confirmed — the launch deadline changes.", "Design"),
                        source("later", 4, "Monday is the effective date.", "Design")],
            "Documentation": [source("other-room", 3, "This separate room has a different deadline.", "Design")],
        })
        self.windows = MatchWindows(self.archive)
        self.match = self.archive.index.by_node["match"]

    def test_context_stays_in_room_and_phase_and_preserves_source_order(self):
        text, shown = match_context([self.match], self.windows, set(), lambda item: item.render(), len, 1_000)
        self.assertEqual(shown, {"first", "match", "later"})
        self.assertIn("Search match: match", text)
        self.assertLess(text.index("proposed for Friday"), text.index("deadline changes"))
        self.assertLess(text.index("deadline changes"), text.index("effective date"))

    def test_budget_fall_back_keeps_the_match_with_exact_body(self):
        expected = "Search match: match\n\n" + self.match.render()
        text, shown = match_context([self.match], self.windows, set(), lambda item: item.render(), len, len(expected))
        self.assertEqual(text, expected)
        self.assertEqual(shown, {"match"})
        self.assertEqual(match_context([self.match], self.windows, set(), lambda item: item.render(), len, 1),
                         ("", set()))
