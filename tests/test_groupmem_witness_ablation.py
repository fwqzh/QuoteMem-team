import unittest

from examples.groupmem_witness_ablation import select


class WitnessSelectionTests(unittest.TestCase):
    def test_bound_complete_selection_keeps_printed_source_order(self):
        self.assertEqual(
            select('{"status":"complete","sources":["E2","E1"]}', {"E1": "first", "E2": "second"}),
            ("complete", ("E2", "E1")),
        )

    def test_complete_requires_visible_distinct_sources(self):
        for payload in (
            '{"status":"complete","sources":[]}',
            '{"status":"complete","sources":["E9"]}',
            '{"status":"complete","sources":["E1","E1"]}',
            '{"status":"absent","sources":["E1"]}',
        ):
            with self.subTest(payload=payload):
                self.assertEqual(select(payload, {"E1": "first"}), ("invalid", ()))
