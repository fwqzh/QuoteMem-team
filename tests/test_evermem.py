"""EverMemBench retrieval helpers: evidence expansion, chunking, and recall."""

import unittest

from examples.evermem_error_analysis import analyze
from examples.evermem_qa import category, final, parse_choice, select
from examples.evermem_retrieval import aggregate, build_chunks, gold_ids, parse_indices, recall_metrics


class EverMemTest(unittest.TestCase):
    def test_reference_indices_expand_ranges_and_lists(self):
        self.assertEqual(parse_indices("1, 4-6, 8, 10-11"), {1, 4, 5, 6, 8, 10, 11})

    def test_chunks_keep_date_group_and_message_ids(self):
        dialogue = [{"date": "2025-01-01", "dialogues": {"Group 1": [
            {"message_index": 1, "speaker": "a", "time": "t1", "dialogue": "one"},
            {"message_index": 2, "speaker": "b", "time": "t2", "dialogue": "two"},
            {"message_index": 3, "speaker": "a", "time": "t3", "dialogue": "three"},
        ]}}]
        chunks = build_chunks(dialogue, 2)
        self.assertEqual(len(chunks), 2)
        source, assertion, ids = chunks[0]
        self.assertEqual(source, "evermem:2025-01-01:Group 1:1-2")
        self.assertEqual(ids, ["2025-01-01|Group 1|1", "2025-01-01|Group 1|2"])
        self.assertIn("one", assertion)

    def test_qa_helpers_parse_and_sample(self):
        self.assertEqual(category({"id": "MA_C_Top01_001"}), "C")
        self.assertEqual(final("reason\nFinal: D"), "D")
        self.assertEqual(final("**Final:** 42"), "42")
        self.assertEqual(parse_choice("D"), "D")
        self.assertEqual(parse_choice("The answer is (B)."), "B")
        self.assertIsNone(parse_choice("Final: unknown"))
        questions = [{"id": f"MA_{name}_Top01_{index}"} for name in ("C", "C", "C", "MH", "MH")
                     for index in range(1)]
        chosen = select(questions, 2)
        self.assertEqual(len(chosen), 4)
        self.assertEqual([category(item) for item in chosen], ["C", "C", "MH", "MH"])

    def test_error_analysis_separates_gold_presence(self):
        dialogue = [{"date": "2025-01-01", "dialogues": {"Group 1": [
            {"message_index": 1, "speaker": "a", "time": "t1", "dialogue": "one"},
            {"message_index": 2, "speaker": "b", "time": "t2", "dialogue": "two"},
        ]}}]
        questions = [{"id": "F_SH_Top01_001", "Q": "q", "A": "one",
                      "R": [{"date": "2025-01-01", "group": "Group 1", "message_index": "1"}],
                      "options": None}]
        evaluation = {"detailed_results": [{"question_id": "F_SH_Top01_001", "is_correct": True}]}
        searches = [{"question_id": "F_SH_Top01_001",
                     "retrieved_memories": ["evermem:2025-01-01:Group 1:1-2\ntext"]}]
        report = analyze(dialogue, questions, evaluation, searches)
        self.assertEqual(report["OE"]["questions"], 1)
        self.assertEqual(report["OE"]["correct"], 1)
        self.assertEqual(report["OE"]["gold_present"], 1)
        self.assertEqual(report["OE"]["correct_with_gold"], 1)

    def test_gold_and_recall_metrics(self):
        question = {"R": [{"date": "2025-01-01", "group": "Group 1", "message_index": "1-2"}]}
        gold = gold_ids(question)
        self.assertEqual(gold, {"2025-01-01|Group 1|1", "2025-01-01|Group 1|2"})
        self.assertEqual(recall_metrics(gold, gold), {"recall": 1.0, "any": True, "all": True})
        self.assertEqual(recall_metrics({"2025-01-01|Group 1|1"}, gold),
                         {"recall": 0.5, "any": True, "all": False})
        report = aggregate([{"recall": 1.0, "any": True, "all": True},
                            {"recall": 0.5, "any": True, "all": False}])
        self.assertEqual(report["questions"], 2)
        self.assertAlmostEqual(report["recall@10"], 0.75)
        self.assertAlmostEqual(report["any@10"], 1.0)
        self.assertAlmostEqual(report["all@10"], 0.5)


if __name__ == "__main__":
    unittest.main()
