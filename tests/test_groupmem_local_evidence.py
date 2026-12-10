import unittest

from examples.groupmem_local_evidence import Highlight, highlights


class LocalEvidenceTests(unittest.TestCase):
    def test_offsets_cannot_leak_from_question_to_document(self):
        offsets = [(0, 5), (0, 9), (10, 16), (200, 204), (205, 216), (0, 0)]
        sides = [0, 1, 1, 1, 1, None]
        probabilities = [0.99, 0.4, 0.8, 0.5, 0.02, 0.99]
        self.assertEqual(highlights(offsets, sides, probabilities), [Highlight(0, 16, 0.8)])
