"""Check scoped archive lookups and the final evidence boundary."""

import json
import unittest

from examples.groupmem_evidence_inquiry import ArchiveCatalog, Lookup, investigate, make_lookup, reader_context


def row(node, day, text, *, phase="Intake Review", parent=None, speaker="User_2"):
    return {"msg_node": node, "timestamp": f"2026-01-{day:02}T08:00:00", "author": speaker,
            "role": "Reviewer", "content": text, "phase_name": phase, "reply_to": parent}


class EvidenceInquiryTest(unittest.TestCase):
    def setUp(self):
        rooms = {
            "Onboarding": [
                row("Msg_1", 1, "Proposal: publish the intake summary on Monday."),
                row("Msg_2", 2, "Confirmed: switch intake summary to Wednesday.", parent="Msg_1"),
                row("Msg_3", 3, "Intake summary will be public in February.", phase="Release Review"),
            ],
            "Operations": [row("Msg_4", 4, "Agreed: intake summary for my own team is on Friday.", parent="Msg_1")],
        }
        self.catalog = ArchiveCatalog(rooms)

    def test_latest_scope_excludes_other_phase_and_unknown_room(self):
        current = Lookup("intake summary", channel="Onboarding", phase="Intake Review",
                         anchor="Msg_1", mode="latest")
        self.assertEqual([r.node for r in self.catalog.search(current, set())], ["Msg_2"])
        self.assertEqual(list(self.catalog.search(Lookup("summary", channel="Missing"), set())), [])
        self.assertIsNone(make_lookup({"anchor": "Msg_7", "mode": "near"}, {"Msg_1", "Msg_2"}))
        self.assertEqual([r.node for r in self.catalog.search(Lookup("", anchor="Msg_1", mode="replies"), {"Msg_1"})],
                         ["Msg_2"])

    def test_first_round_sources_are_visible_only_when_retained_or_replayed(self):
        source = self.catalog.index.by_node
        hands = []

        def call(stage, system, user):
            hands.append((stage, user))
            if stage == "plan":
                return json.dumps({"lookups": [{"query": "summary", "phase": "Intake Review", "channel": "Onboarding",
                                               "anchor": "Msg_1", "mode": "latest"}]})
            if stage == "review":
                return json.dumps({"retain": ["Msg_2"], "lookups": [{"query": "summary", "phase": "Release Review"}]})
            return json.dumps({"answer": "Wednesday", "support": ["Msg_2", "Msg_4"], "counter": ["Msg_3"]})

        def string_tokens(text):
            self.assertIsInstance(text, str)
            return len(text)

        result = investigate(self.catalog, "What is the latest intake summary deadline?", "User_2",
                             [source["Msg_1"].render()], [], call, string_tokens)
        self.assertEqual(result["support"], ["Msg_2"])
        self.assertEqual(result["counter"], ["Msg_3"])
        self.assertEqual(result["quotes"], [source["Msg_2"].render(), source["Msg_3"].render()])
        self.assertIn("Wednesday", hands[1][1])
        self.assertEqual(result["lookups"], 2)
        self.assertTrue(result["valid"])
        cap = len(source["Msg_2"].render()) + len(source["Msg_1"].render()) + 1
        out = reader_context([source["Msg_1"].render()], result["quotes"], lambda chunks: sum(map(len, chunks)), cap)
        self.assertEqual(out, [source["Msg_1"].render(), source["Msg_2"].render()])
