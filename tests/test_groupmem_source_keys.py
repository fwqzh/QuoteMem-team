import json
import unittest

from examples.groupmem_source_keys import parse, prompt
from examples.groupmem_updates import TranscriptIndex


class SourceKeyTests(unittest.TestCase):
    def setUp(self):
        self.messages = list(TranscriptIndex({
            "Build": [{"msg_node": "Msg_1", "author": "QA", "role": "Tester", "timestamp": "2025-07-09T10:10:00",
                       "content": "For the canary rollout, rerun the regression suite before noon."}],
        }).by_node.values())

    def parse(self, **fields):
        return parse(json.dumps({"rows": [{
            "i": 1, "quote": "rerun the regression suite before noon.",
            "key": "What should QA rerun before the canary rollout?",
        } | fields]}), self.messages)

    def test_valid_key_retains_exact_source_offset(self):
        entry, = self.parse()
        self.assertEqual(entry.span.message.node, "Msg_1")
        self.assertEqual(entry.span.quote, "rerun the regression suite before noon.")
        self.assertIn(entry.span.quote, prompt(self.messages))

    def test_wrong_index_and_nonoriginal_text_are_rejected(self):
        self.assertEqual(self.parse(i=True), ())
        self.assertEqual(self.parse(quote="rerun the full build at noon."), ())

    def test_blank_valid_packet_is_distinct_from_invalid_json(self):
        self.assertEqual(parse('{"rows":[]}', self.messages), ())
        self.assertIsNone(parse('{"rows":[', self.messages))
