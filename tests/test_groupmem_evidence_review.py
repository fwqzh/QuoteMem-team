import json
import unittest

from examples.groupmem_evidence_review import Option, choice, options, pack, render


class EvidenceReviewTest(unittest.TestCase):
    def test_review_must_quote_the_body_of_a_visible_passage(self):
        options_by_label = {"A": Option("prior", "Tuesday"), "B": Option("direct", "Wednesday")}
        evidence = [("E1", "[Release decision, not a Tuesday policy]\nProceed on Wednesday morning.")]
        def reply(source, excerpt):
            return json.dumps({"choice": "B", "support": [{"source": source, "quote": excerpt}]})
        selected, proof = choice(reply("E1", "Proceed on Wednesday morning."), options_by_label, evidence)
        self.assertEqual((selected, len(proof)), ("direct", 1))
        for source, quote in (("E2", "Proceed on Wednesday morning."), ("E1", "not a Tuesday policy"),
                              ("E1", "Wednesday afternoon")):
            self.assertEqual(choice(reply(source, quote), options_by_label, evidence), ("prior", []))

    def test_evidence_budget_and_alternate_sources_are_deterministic(self):
        a = ["[First]\nThe new deadline is Tuesday.", "[Second]\nOlder draft on Monday."]
        b = ["[Third]\nConfirmed Thursday on the delivery call.", a[0]]
        evidence = pack(a, b, len, 95)
        self.assertLessEqual(len(render(evidence)), 95)
        self.assertEqual([r[0] for r in evidence], ["E1", "E2"])
        candidates = options({"prior": "Tuesday.", "direct": "Tuesday", "cited": "Thursday"}, lambda values: values.reverse())
        self.assertEqual({x.name for x in candidates.values()}, {"prior", "cited"})
