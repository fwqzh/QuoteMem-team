import unittest

from examples.groupmem_episode_reader import UNAVAILABLE, verified_answer


class EpisodeReaderTest(unittest.TestCase):
    def test_answer_requires_original_quote_and_correct_passage_identity(self):
        good = '{"status":"supported","answer":"Monday","citations":[{"passage":1,"quote":"Approved for Monday."}]}'
        passages = ["Approved for Monday.", "A proposed Friday was rejected."]
        self.assertEqual(verified_answer(good, passages)[0], "Monday")
        self.assertIsNone(verified_answer(good.replace('"passage":1', '"passage":2'), passages))
        self.assertIsNone(verified_answer(good.replace('Approved', 'Tentative'), passages))

    def test_reader_returns_conventional_unavailable_answer(self):
        raw = '{"status":"unavailable","answer":"","citations":[]}'
        self.assertEqual(verified_answer(raw, []), (UNAVAILABLE, []))
