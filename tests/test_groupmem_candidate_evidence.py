import json
import unittest

from examples.groupmem_candidate_evidence import exact_choice, read_evidence, selected_option


class CandidateEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.scope = {"S1": "The build cutoff is August 15 for Finance.",
                      "S2": "Product must name the backup approver before the review."}

    def test_missing_original_invalidates_a_proposed_complete_value(self):
        reply = {"facts": [{"claim": "Finance cutoff", "state": "settled", "source": "S1",
                            "quote": self.scope["S1"]}], "value": "August 15",
                 "witnesses": [{"source": "S2", "quote": self.scope["S1"]}]}
        report = read_evidence(json.dumps(reply), self.scope)
        self.assertEqual(len(report.facts), 1)
        self.assertEqual(report.value, "")
        self.assertEqual(exact_choice(report, {"A": "August 11", "B": "August 15"}, "A"), "A")

    def test_exact_binding_preserves_candidate_and_avoids_date_prefix(self):
        reply = {"facts": [], "value": "August 1", "witnesses": [{"source": "S1", "quote": self.scope["S1"]}]}
        options = {"A": "August 11", "B": "August 1", "C": "August 15."}
        report = read_evidence(json.dumps(reply), self.scope)
        self.assertEqual(exact_choice(report, options, "A"), "A")
        report = read_evidence(json.dumps({**reply, "value": "August 15"}), self.scope)
        self.assertEqual(exact_choice(report, options, "A"), "C")

    def test_tie_and_invented_quotes_retain_the_existing_answer(self):
        options = {"A": "August 11", "B": "August 15"}
        self.assertEqual(selected_option('{"choice":"B","state":"tie","support":[]}', options, self.scope, "A"),
                         ("A", ()))
        reply = {"choice": "B", "state": "supported", "support": [{"source": "S2", "quote": self.scope["S1"]}]}
        self.assertEqual(selected_option(json.dumps(reply), options, self.scope, "A"), ("A", ()))
        reply["support"][0]["source"] = "S1"
        self.assertEqual(selected_option(json.dumps(reply), options, self.scope, "A"), ("B", (("S1", self.scope["S1"]),)))

    def test_unresolved_can_select_a_refusal_with_an_original_open_assignment(self):
        options = {"A": "Product", "B": "The evidence does not specify the backup approver."}
        reply = {"choice": "B", "state": "unresolved", "support": [{"source": "S2", "quote": self.scope["S2"]}]}
        label, quotes = selected_option(json.dumps(reply), options, self.scope, "A")
        self.assertEqual((label, quotes), ("B", (("S2", self.scope["S2"]),)))
