import unittest
from unittest.mock import Mock

from examples.groupmem_calendar_safe_guard import calendar_request, review_disputed_fact


class CalendarSafeGuardTest(unittest.TestCase):
    def test_time_and_duration_questions_stay_with_the_main_reader(self):
        model = Mock()
        for question in ("By what date must we ship?", "When will the review close?",
                         "How many business days are left?", "What time is the meeting?"):
            with self.subTest(question=question):
                guess = review_disputed_fact(question, "Li", "Friday", ["Unknown."], [], model)
                self.assertEqual(guess.answer, "Friday")
                self.assertFalse(guess.reviewed)
        model.assert_not_called()

    def test_mentions_of_dates_can_qualify_a_question_about_ownership(self):
        self.assertFalse(calendar_request("Who approved the Friday release?"))
        model = Mock(return_value=('{"decision":"keep"}', 'stop'))
        result = review_disputed_fact("Who approved the Friday release?", "Li", "Mina", ["Unknown."], [], model)
        self.assertTrue(result.reviewed)
        model.assert_called_once()
