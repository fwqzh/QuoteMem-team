from datetime import datetime
import unittest

from tokenizers import Tokenizer, models, pre_tokenizers

from examples.groupmem_bge_segments import OVERLAP, TOKEN_LIMIT, continuations
from examples.groupmem_updates import Message


class BgeSegmentsTest(unittest.TestCase):
    def setUp(self):
        self.tokenizer = Tokenizer(models.WordLevel(
            {"[UNK]": 0, "[CLS]": 1, "[SEP]": 2, "Engineering.": 3, "Owner.": 4}, unk_token="[UNK]"))
        self.tokenizer.pre_tokenizer = pre_tokenizers.WhitespaceSplit()
        date = datetime(2026, 12, 10, 12)
        self.message = Message("a", "Engineering", date.isoformat(), date, "Noah", "Owner", None,
                               " ".join("term" + str(i) for i in range(260)),
                               frozenset(), False, False, False)

    def test_tail_covers_every_unindexed_token_with_original_offsets(self):
        segments = continuations(self.tokenizer, self.message)
        self.assertGreater(len(segments), 1)
        first_tail = self.message.text[segments[0].start:segments[0].end]
        expected = TOKEN_LIMIT - 2 - 2 - OVERLAP
        self.assertEqual(first_tail.split()[0], f"term{expected}")
        self.assertEqual(segments[-1].end, len(self.message.text))
        for segment in segments:
            self.assertEqual(segment.tokens[:3], (1, 3, 4))
            self.assertEqual(segment.tokens[-1], 2)
            self.assertLessEqual(len(segment.tokens), TOKEN_LIMIT)
        for before, after in zip(segments, segments[1:]):
            common = self.message.text[after.start:before.end]
            self.assertEqual(len(common.split()), OVERLAP)
