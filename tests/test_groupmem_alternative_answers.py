import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from examples.groupmem_alternative_answers import checksum, load_alternatives


class AlternativeAnswersTest(unittest.TestCase):
    def setUp(self):
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.folders = [Path(scratch.name) / str(i) for i in range(3)]
        self.reference = {"cases": ["case"], "model": "reader", "prompts_sha256": "prompt", "dataset_commit": "rev"}
        for i, folder in enumerate(self.folders):
            folder.mkdir()
            (folder / "protocol.json").write_text(json.dumps(self.reference))
            self.write_row(i, {"case": "case", "answer": f"answer {i}", "correct": i == 1})

    def write_row(self, i, row):
        folder = self.folders[i]
        pairs = folder / "pairs.jsonl"
        pairs.write_text(json.dumps(row) + "\n")
        (folder / "audit.json").write_text(json.dumps({
            "file_hashes": {pairs.name: checksum(pairs)}, "protocol_sha256": checksum(folder / "protocol.json")}))

    def test_only_text_is_available_to_the_reader(self):
        answers, seals = load_alternatives(self.folders, self.reference)
        self.assertEqual(answers, {"case": ["answer 0", "answer 1", "answer 2"]})
        self.assertEqual(len(seals), 3)

    def test_tampering_duplicate_archive_and_different_roster_are_rejected(self):
        with self.assertRaises(ValueError):
            load_alternatives([self.folders[0]] * 3, self.reference)
        (self.folders[0] / "pairs.jsonl").write_text("{}")
        with self.assertRaises(ValueError):
            load_alternatives(self.folders, self.reference)
        self.write_row(0, {"case": "wrong", "answer": "Mina"})
        with self.assertRaises(ValueError):
            load_alternatives(self.folders, self.reference)
