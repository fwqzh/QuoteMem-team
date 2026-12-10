import json
import unittest
from unittest.mock import Mock

from examples.groupmem_guarded_reader import ABSTAIN, review_answer


class GuardedReaderTest(unittest.TestCase):
    originals = [{"head": "Friday / release", "node": "release/7",
                  "body": "The owner will be chosen on Monday."}]

    def check(self, draft, alternatives, model, question="Who owns the release?"):
        return review_answer(question, "Li", draft, alternatives, self.originals, model)

    def response(self, quote, source="S1"):
        return json.dumps({"decision": "abstain", "witness": {"quote": quote, "source": source}}), "stop"

    def test_preserve_agreement_and_existing_refusals_without_calling_model(self):
        model = Mock()
        for draft, alternatives in [("Mina", ["Al"]), ("Unknown.", ["Unknown."]), ("", ["Unknown."])]:
            result = self.check(draft, alternatives, model)
            self.assertEqual(result.answer, draft)
            self.assertFalse(result.reviewed)
        model.assert_not_called()

    def test_disputed_fact_requires_a_verbatim_quote_from_the_cited_message(self):
        for quote, source in [("The owner will be chosen on Monday.", "S2"),
                              ("The owner will be named on Monday.", "S1")]:
            model = Mock(return_value=self.response(quote, source))
            self.assertEqual(self.check("Mina", ["Unknown."], model).answer, "Mina")
        quote = self.originals[0]["body"]
        model = Mock(return_value=self.response(quote))
        result = self.check("Mina", ["Unknown."], model)
        self.assertEqual((result.answer, result.source, result.quote), (ABSTAIN, "release/7", quote))
        self.assertTrue(result.reviewed)

    def test_preserve_date_when_it_appears_in_the_witness(self):
        model = Mock(return_value=self.response(self.originals[0]["body"]))
        result = self.check("Monday", ["Unknown."], model, "When will the team choose the owner?")
        self.assertTrue(result.kept_date)
        self.assertEqual(result.answer, "Monday")

    def test_truncated_review_retries_and_cannot_withdraw_on_truncation(self):
        reply, _ = self.response(self.originals[0]["body"])
        model = Mock(side_effect=[("", "length"), (reply, "length")])
        result = self.check("Mina", ["Unknown."], model)
        self.assertEqual(result.answer, "Mina")
        self.assertEqual([c.args[-2:] for c in model.call_args_list], [(True, 8192), (False, 8192)])
