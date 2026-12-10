from datetime import datetime, timedelta
from types import SimpleNamespace
import unittest

from examples.groupmem_decision_contrast import DecisionContrast, render_contrasts
from examples.groupmem_decision_pair_inventory import offer_pairs, selected_pairs
from examples.groupmem_source_spans import SourceSpan

START = datetime(2026, 1, 2)


def excerpt(node, text, minutes, parent=None):
    stamp = START + timedelta(minutes=minutes)
    source = SimpleNamespace(node=node, text=text, time=stamp, timestamp=stamp.isoformat(),
                             parent=parent, channel="Project", author="Maya", role="Lead")
    return SourceSpan(source, 0, len(text))


class DecisionContrastTests(unittest.TestCase):
    def setUp(self):
        self.earlier = excerpt("Msg_1", "The export queue uses the existing policy.", 1)
        self.later = excerpt("Msg_2", "Replace the export queue with a dedicated worker.", 2)
        self.reader = DecisionContrast.__new__(DecisionContrast)
        self.reader.messages = {item.message.node: item.message for item in (self.earlier, self.later)}
        self.reader.archive = SimpleNamespace(
            membership={"Msg_1": ("one",), "Msg_2": ("one",)},
            transcript=SimpleNamespace(term_weights={"export": 4, "queue": 4}),
        )
        self.reader.families = {}

    def test_renders_the_same_original_quotes_in_both_arms(self):
        inventory = {"E1": self.earlier, "E2": self.later}
        result = self.reader.validate('{"pairs":[{"earlier":"E1","later":"E2","subject":"export queue"}]}', inventory)
        self.assertTrue(self.reader.has_candidate(inventory))
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0].status, "revision wording")
        self.assertIn("Later excerpt", render_contrasts(inventory, result, labeled=True))
        for mode in (True, False):
            rendered = render_contrasts(inventory, result, labeled=mode)
            self.assertIn(self.earlier.quote, rendered)
            self.assertIn(self.later.quote, rendered)

    def test_rejects_wrong_scope_reverse_time_and_unfounded_subject(self):
        inventory = {"E1": self.earlier, "E2": self.later}
        self.assertEqual(self.reader.validate(
            '{"pairs":[{"earlier":"E1","later":"E2","subject":"dedicated worker"}]}', inventory), ())
        self.assertEqual(self.reader.validate(
            '{"pairs":[{"earlier":"E2","later":"E1","subject":"export queue"}]}', inventory), ())
        self.reader.archive.membership["Msg_2"] = ("other",)
        self.assertEqual(self.reader.validate(
            '{"pairs":[{"earlier":"E1","later":"E2","subject":"export queue"}]}', inventory), ())

    def test_tentative_revision_does_not_claim_adoption(self):
        proposal = excerpt("Msg_2", "If needed, replace the export queue with a dedicated worker.", 2)
        result = self.reader.validate(
            '{"pairs":[{"earlier":"E1","later":"E2","subject":"export queue"}]}',
            {"E1": self.earlier, "E2": proposal})
        self.assertEqual(result[0].status, "tentative wording")

    def test_offers_linked_pairs_by_id(self):
        inventory = {"E1": self.earlier, "E2": self.later}
        offered = offer_pairs(self.reader, "What changed for the export queue?", inventory)
        self.assertEqual(list(offered), ["P1"])
        pair = offered["P1"]
        self.assertEqual((pair.earlier, pair.later, pair.subject), ("E1", "E2", "export queue"))
        self.assertEqual(selected_pairs('{"ids":["P1","P1"]}', offered), (pair,))
        self.assertEqual(selected_pairs('{"ids":["P2"]}', offered), ())

    def test_does_not_offer_cross_scope_pairs(self):
        self.reader.archive.membership["Msg_2"] = ("other",)
        self.assertFalse(offer_pairs(self.reader, "What changed for the export queue?",
                                     {"E1": self.earlier, "E2": self.later}))
