"""Guard budgeted evidence selection and official replay coverage."""

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch

from examples.benchmark_queries import decode_plan, merge_ranked
from examples.groupassist_evidence import dialogue_turns, neighboring_turns
from examples.groupmem import REVISION, Question, annotate_dates, chunks, focus_thread_turns, mix_messages_and_threads
from examples.groupmem_judge import call_replay_chat, prepare_replay
from examples.longmemeval import pack, resume_answers


class BenchmarkProtocolTest(unittest.TestCase):
    def test_groupassist_combines_shared_turn_ids_and_bounds_neighborhood_to_history(self):
        turns = dialogue_turns([[2, "a", "上海"], [0, "b", "previous"], [2, "b", "项目"], [3, "a", "future"]])
        self.assertEqual([turn for turn, _ in turns], [0, 2, 3])
        self.assertIn("上海", turns[1][1])
        self.assertIn("项目", turns[1][1])
        self.assertEqual(neighboring_turns([1], 2), [1, 0])

    def test_deepseek_replay_retries_answers_and_keeps_judge_budget_separate(self):
        chat = Mock(side_effect=["", "Final: supported", "Final: Correct"])
        client = object()
        args = chat, client, "deepseek-flash", "system", "user"
        self.assertEqual(call_replay_chat(*args, 512, 8192, 2048), "Final: supported")
        self.assertEqual(call_replay_chat(*args, 256, 8192, 2048), "Final: Correct")
        calls = [call.kwargs for call in chat.call_args_list]
        self.assertEqual([call["max_tokens"] for call in calls], [8192, 8192, 2048])
        self.assertEqual([call["extra_body"]["thinking"]["type"] for call in calls],
                         ["enabled", "disabled", "disabled"])

    def test_groupmem_replay_uses_dashscope_thinking_fields(self):
        chat = Mock(side_effect=["", "Final: supported", "Final: Correct"])
        args = chat, object(), "deepseek-v4-flash-0731", "system", "user"
        self.assertEqual(call_replay_chat(*args, 512, 8192, 2048, dashscope=True), "Final: supported")
        self.assertEqual(call_replay_chat(*args, 256, 8192, 2048, dashscope=True), "Final: Correct")
        self.assertEqual([call.kwargs["extra_body"] for call in chat.call_args_list],
                         [{"enable_thinking": True}, {"enable_thinking": False}, {"enable_thinking": False}])

    def test_model_search_plan_has_a_hard_limit_and_distinct_fallback(self):
        self.assertEqual(decode_plan('{"queries":[" original ","First","first","Second","Third","Fourth"]}', "original"),
                         ["First", "Second", "Third"])
        self.assertEqual(decode_plan('{"queries":[]}', "original"), [])
        self.assertIsNone(decode_plan('{"queries":"invalid"}', "original"))

    def test_expanded_candidates_keep_the_original_prefix_and_deduplicate(self):
        self.assertEqual(merge_ranked([1, 2, 3, 4, 5], [[2, 7, 8], [7, 9]], limit=5, reserve=2),
                         [1, 2, 7, 9, 8])
        self.assertEqual(merge_ranked([1, 2, 3, 4], [[]], limit=3, reserve=1), [1, 2, 3])

    def test_mixed_granularity_keeps_threads_and_skips_duplicated_messages(self):
        threads = ["thread: same evidence", *[f"thread {i}" for i in range(1, 10)]]
        messages = ["[user]\nsame evidence", *[f"[user]\nother evidence {i}" for i in range(5)]]
        self.assertEqual(mix_messages_and_threads(threads, messages), threads[:6] + messages[1:5])

    def test_focused_thread_preserves_source_and_contiguous_turns(self):
        headers = ["release / start / end", "release"]
        turns = ["A: weekly sync", "B: rollout moved", "A: confirmed", "B: deadline is Monday", "A: thanks"]
        passage = "\n".join(headers + turns)
        self.assertEqual(list(focus_thread_turns("rollout deadline", [passage])), ["\n".join(headers + turns[1:4])])
        self.assertEqual(list(focus_thread_turns("unrelated", [passage])), [passage])

    def test_chunk_size_controls_the_message_window(self):
        messages = [{"msg_node": f"n{i}", "timestamp": f"2025-01-01T00:0{i}:00", "author": "u",
                     "role": "r", "content": f"m{i}"} for i in range(5)]
        result = list(chunks("chan", messages, 2))
        self.assertEqual(len(result), 3)
        self.assertEqual([item[1].count("u (r):") for item in result], [2, 2, 1])

    def test_date_annotation_resolves_weekdays_against_the_message(self):
        passage = "release\n2025-07-31T10:00:00 User_1 (PM): confirm by Thursday, not tomorrow"
        annotated = annotate_dates(passage)
        self.assertIn("2025-07-31T10:00:00 [Thu]", annotated)
        self.assertIn("Thursday (2025-07-31)", annotated)
        self.assertIn("tomorrow (2025-08-01)", annotated)

    def test_date_annotation_accepts_evermembench_space_timestamps(self):
        passage = "2025-10-22 14:15:00 A: ship by Thursday"
        annotated = annotate_dates(passage)
        self.assertIn("2025-10-22 14:15:00 [Wed]", annotated)
        self.assertIn("Thursday (2025-10-23)", annotated)

    def test_truncated_turn_is_not_counted_as_visible_evidence(self):
        sessions = [SimpleNamespace(session_id="source", source_date="2026/12/01", messages=[
            SimpleNamespace(role="user", content="short", message_id="first"),
            SimpleNamespace(role="assistant", content="a long response" * 10, message_id="second"),
        ])]
        result = pack(sessions, [0], 55)
        self.assertEqual(result["session_ids"], ["source"])
        self.assertEqual(result["visible_message_ids"], ["first"])
        self.assertEqual(len(result["contexts"][0]), 55)

    def test_upstream_reload_binds_ranked_passages_to_complete_case_ids(self):
        case = Question("id", "multi_hop", "U1", "Asked by U1: What: exactly?", "gold")
        export = {"revision": REVISION, "metric": "groupmembench_ranked_passages_v1", "domain": "Healthcare",
                  "per_type": 1, "question_count": 1, "hybrid": {"id": ["evidence"]}}
        with patch("examples.groupmem_judge.questions", return_value=[case]):
            records, messages, lookup = prepare_replay(None, export, "hybrid")
            self.assertEqual(records[0]["question"], "What: exactly?")
            self.assertEqual(messages, [{"text": "evidence"}])
            self.assertEqual(lookup, {"U1 What: exactly?": [0]})
            with self.assertRaisesRegex(ValueError, "coverage"):
                prepare_replay(None, {**export, "hybrid": {}}, "hybrid")
            expanded = {**export, "hybrid": {"id": [f"source {i}" for i in range(11)]}}
            with self.assertRaisesRegex(ValueError, "ten"):
                prepare_replay(None, expanded, "hybrid")
            _, messages, lookup = prepare_replay(None, expanded, "hybrid", top_k=11)
            self.assertEqual(messages[-1], {"text": "source 10"})
            self.assertEqual(lookup["U1 What: exactly?"][-1], 10)

    def test_resume_requires_same_reader_and_retrieval_settings(self):
        report = {"source_revision": "revision", "source_sha256": "source", "variant": "s_cleaned",
                  "case_count": 2, "top_k": 10, "context_chars": 40000,
                  "arms": {"turn_focus": {"answered": 1, "answer_model": "reader"}}}
        cases = [SimpleNamespace(case_id="a"), SimpleNamespace(case_id="b")]
        with TemporaryDirectory() as folder:
            path = Path(folder) / "turn_focus-hypotheses.jsonl"
            (path.parent / "report.json").write_text(json.dumps(report), encoding="utf-8")
            path.write_text('{"question_id":"a","hypothesis":"first answer"}\n', encoding="utf-8")
            self.assertEqual(resume_answers(path, report, cases, "turn_focus", "reader")["a"].answer,
                             "first answer")
            with self.assertRaisesRegex(ValueError, "different"):
                resume_answers(path, {**report, "top_k": 5}, cases, "turn_focus", "reader")
