"""EverMemBench retrieval helpers: evidence expansion, chunking, and recall."""

import hashlib
import io
import json
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch

from examples import evermem_qa
from examples.evermem_error_analysis import analyze
from examples.evermem_evidence import adjacent_order, pack, passage_groups, window_anchors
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

    def test_structure_stays_in_channel_and_packs_whole_utf8_passages(self):
        messages = [{"message_index": i, "speaker": "a", "time": "t", "dialogue": "记忆"}
                    for i in range(1, 8)]
        blocks, windows, neighbors = passage_groups([
            {"date": "2025-01-01", "dialogues": {"A": messages, "B": messages[:1]}},
            {"date": "2025-01-02", "dialogues": {"A": messages[:1]}},
        ])
        self.assertEqual(neighbors, {0: (1,), 1: (0,), 2: (), 3: ()})
        self.assertEqual(list(adjacent_order([0, 2], neighbors)), [0, 2, 1])
        texts, ids, size = pack([windows[0], blocks[0]], blocks[0].size)
        self.assertEqual(texts, [blocks[0].text])
        self.assertEqual(ids, {f"2025-01-01|A|{i}" for i in range(1, 5)})
        self.assertEqual(size, len(texts[0].encode("utf-8")))

    def test_window_rank_promotes_blocks_with_relevant_surrounding_context(self):
        ranked = window_anchors([0, 1, 2, 3], [0, 1, 2, 3, 4], [4, 0, 2, 3])
        self.assertEqual(ranked, [1, 0, 2, 3])

    def test_frozen_reader_retries_empty_content_and_records_independent_judge(self):
        questions = [{"id": "F_SH_01", "Q": "Which?", "A": "A", "options": {"A": "Atlas"}},
                     {"id": "F_MH_02", "Q": "Who?", "A": "Jo"},
                     {"id": "F_MH_03", "Q": "Where?", "A": "Dover"}]
        qa = json.dumps(questions).encode()

        def reply(content):
            return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=content))],
                                   usage=SimpleNamespace(prompt_tokens=10, completion_tokens=2))

        reader, judge = Mock(), Mock()
        reader.chat.completions.create.side_effect = [reply(""), reply("Final: A"), reply("Final: Jo"), reply(""), reply("")]
        judge.chat.completions.create.return_value = reply("Final: Correct")
        with TemporaryDirectory() as temp:
            source, bundle, output = (Path(temp, name) for name in ("qa.json", "passages.json", "report.json"))
            source.write_bytes(qa)
            bundle.write_text(json.dumps({"qa_sha256": hashlib.sha256(qa).hexdigest(), "questions": len(questions),
                                          "reader_bytes": 40, "dialogue_sha256": "example",
                                          "export_arm": "adjacent", "contexts": {q["id"]: ["Evidence"] for q in questions}}))
            argv = ["evermem_qa", "--qa", str(source), "--evidence-replay", str(bundle), "--output", str(output),
                    "--model", "deepseek-flash", "--judge-model", "judge", "--workers", "1"]
            env = {"OPENAI_API_KEY": "fixture-reader", "EVERMEM_JUDGE_BASE_URL": "https://judge.invalid/v1",
                   "EVERMEM_JUDGE_API_KEY": "fixture-judge"}
            with (patch("sys.argv", argv), patch.dict("os.environ", env, clear=True),
                  patch.object(evermem_qa, "OpenAI", side_effect=[reader, judge]), redirect_stdout(io.StringIO())):
                self.assertEqual(evermem_qa.main(), 0)
            report = json.loads(output.read_bytes())
            with self.assertRaisesRegex(ValueError, "different question file"):
                evermem_qa.replay_contexts(bundle, qa + b"\n", questions)
        calls = reader.chat.completions.create.call_args_list
        self.assertEqual([call.kwargs["max_tokens"] for call in calls], [8192] * 5)
        self.assertEqual(calls[1].kwargs["extra_body"]["thinking"]["type"], "disabled")
        self.assertEqual(judge.chat.completions.create.call_args.kwargs["model"], "judge")
        self.assertEqual(report["correct"], 2)
        self.assertEqual(report["empty_answers"], 1)
        self.assertEqual(report["usage"]["reader"]["input_tokens"], 50)
        self.assertEqual(report["usage"]["judge"]["calls"], 1)
        self.assertEqual([row["reply"] for row in report["answers"]], ["A", "Jo", ""])


if __name__ == "__main__":
    unittest.main()
