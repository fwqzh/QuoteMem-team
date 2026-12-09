import unittest

from examples.groupmem_final_packet import final_packet


class FinalPacketTests(unittest.TestCase):
    def test_trailing_packet_preserves_the_answer_and_citations(self):
        result = final_packet('I verified the record.\n```json\n{"answer":"July 18","citations":[{"id":"Msg_7","quote":"July 18 is final"}]}\n```')
        self.assertEqual(result["answer"], "July 18")
        self.assertEqual(result["citations"][0]["id"], "Msg_7")

    def test_does_not_substitute_an_example_or_extract_free_text(self):
        self.assertIsNone(final_packet('The requested shape is {"answer":"example"}. My answer depends on later evidence.'))
        self.assertIsNone(final_packet('The probable answer is July 18.'))
        self.assertIsNone(final_packet('Looking for information.\n{"answer":'))

    def test_accepts_existing_exact_json_format(self):
        self.assertEqual(final_packet('{"answer":"No confirmed assignment","citations":[]}')["answer"], "No confirmed assignment")
