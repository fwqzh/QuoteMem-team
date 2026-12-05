import unittest
from unittest.mock import Mock

from examples.groupmem_archive_answerability import explicitly_missing, resolve_answerability, verify_answerability


class ArchiveAnswerabilityTest(unittest.TestCase):
    def test_negative_project_fact_does_not_trigger_missing_answer(self):
        self.assertFalse(explicitly_missing("The export does not include an approval field."))
        self.assertTrue(explicitly_missing("The conversation does not specify who approved."))
        self.assertFalse(explicitly_missing("Ana approved. A reason is not stated in the retrieved passages."))

    def test_reader_phrases_can_explicitly_report_missing_archive_evidence(self):
        answers = [
            "Unknown.",
            "Not supported by the retrieved passages.",
            "The date is not specified in the supplied conversation.",
            "The retrieved excerpts do not name the approver.",
        ]
        for answer in answers:
            with self.subTest(answer=answer):
                self.assertTrue(explicitly_missing(answer))

    def test_review_only_runs_for_disagreement_about_answerability(self):
        model = Mock()
        answer = resolve_answerability("When?", "Li", "Monday", "Wednesday", {"p": "new"}, model)
        self.assertEqual(answer, ("tool", []))
        model.assert_not_called()

    def test_documented_support_requires_an_available_source(self):
        args = ("Who approved?", "Li", "Unknown", "Ana", {"p": "Ana signed off."})
        self.assertEqual(resolve_answerability(*args, lambda s, u: '{"supported":true,"source_ids":["p"]}'),
                         ("tool", ["p"]))
        self.assertEqual(resolve_answerability(*args, lambda s, u: '{"supported":true,"source_ids":["other"]}'),
                         ("bare", []))

    def test_quote_review_runs_only_for_answerability_disagreements(self):
        model = Mock()
        self.assertEqual(verify_answerability("Who?", "Li", "Ana", "Mina", [], model), ("selected", []))
        model.assert_not_called()

    def test_concrete_answer_requires_a_visible_verbatim_quote(self):
        args = ("Who approved?", "Li", "Not supported by the retrieved messages.", "Ana",
                [("E1", "[Friday / Li]\nAna approved the rollout.")])
        quote = '{"choice":"A","support":[{"source":"E1","quote":"Ana approved the rollout."}]}'
        self.assertEqual(verify_answerability(*args, lambda s, u: quote),
                         ("selected", [{"source": "E1", "quote": "Ana approved the rollout."}]))
        self.assertEqual(verify_answerability(*args, lambda s, u: quote.replace("approved", "accepted")),
                         ("baseline", []))
