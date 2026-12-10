import json
import unittest

from examples.groupmem_numbered_verification import numbered_request, parse_numbered


class NumberedVerificationTests(unittest.TestCase):
    def test_number_points_to_the_exact_candidate_statement_and_exact_source(self):
        answer = "The deadline is Friday. QA will run the tests."
        source = "The deadline moved from Friday to Monday."
        self.assertIn("2. QA will run the tests.", numbered_request("Which deadline?", "Alice", answer, source))
        witness = {"source": "S1", "quote": source, "claim": 1}
        packet = lambda entry: json.dumps({"verdict": "refuted", "witnesses": [entry]})
        result = parse_numbered(packet(witness), answer, {"S1": source})
        self.assertEqual(result.witnesses, (("S1", source, "The deadline is Friday."),))
        self.assertIsNone(parse_numbered(packet(witness | {"claim": 3}), answer, {"S1": source}))
        self.assertIsNone(parse_numbered(packet(witness | {"quote": "Deadline moved to Sunday."}),
                                         answer, {"S1": source}))
