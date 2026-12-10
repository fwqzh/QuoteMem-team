from datetime import date, timedelta
import re
from types import SimpleNamespace
import unittest

from examples.groupmem_event_time_trial import bindings, mentioned_clock
from examples.groupmem_updates import TranscriptIndex


def simple_day(match, timestamp):
    if match['iso']:
        return date.fromisoformat(match['iso'])
    return timestamp.date() + timedelta(days=match['relative'] == 'tomorrow')


CALENDAR = SimpleNamespace(
    CALENDAR_DATE=re.compile(r'\b(?:(?P<iso>20\d{2}-\d{2}-\d{2})|(?P<relative>today|tomorrow)|(?P<weekday>Friday))\b'),
    date_of=simple_day,
)


def message(body):
    index = TranscriptIndex({'Operations': [{'msg_node': 'Msg_1', 'timestamp': '2025-07-27T23:59:59',
                                            'author': 'Dana', 'role': 'Project Lead', 'content': body}]})
    return index.by_node['Msg_1']


class TestGroupmemEventTime(unittest.TestCase):
    def test_separates_two_actors_and_keeps_the_original_deadline_clause(self):
        original = message('@User_10 posts the prompt today, and @SRE stamps the table by EOD tomorrow at 3:30pm.')
        prompt, approval = list(bindings(original, CALENDAR))
        self.assertEqual((prompt.value, prompt.clock), ('2025-07-27', None))
        self.assertEqual((approval.value, approval.clock, approval.relation), ('2025-07-28', '15:30', 'deadline'))
        self.assertEqual(approval.expression.quote, 'tomorrow at 3:30pm')
        self.assertIn('@SRE stamps the table', approval.masked())
        self.assertNotIn('@User_10', approval.clause.quote)

    def test_clock_before_day_still_resolves_its_deadline(self):
        event, = bindings(message('Post the inspection note by 3pm tomorrow.'), CALENDAR)
        self.assertEqual((event.value, event.clock, event.relation), ('2025-07-28', '15:00', 'deadline'))
        self.assertEqual(event.expression.quote, '3pm tomorrow')

    def test_preserves_exclusive_operator_and_never_uses_the_message_clock(self):
        event, = bindings(message('Submit the roster before 2025-08-05.'), CALENDAR)
        self.assertEqual((event.value, event.clock, event.relation), ('2025-08-05', None, 'before'))
        self.assertEqual(event.expression.quote, '2025-08-05')
        self.assertIsNone(mentioned_clock('Friday, then publish at 14:00.', len('Friday'), 'after'))
