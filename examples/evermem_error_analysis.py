"""Compare EverMemBench answers with gold-evidence presence in retrieved chunks.

Reads the official pipeline's evaluation and search result JSON files and
reports, per question type and category, how often the gold evidence was
retrieved and whether the answer was correct. This is a local diagnostic; it
makes no model calls.
"""

import argparse
import json
from collections import defaultdict
from pathlib import Path

from examples.evermem_retrieval import build_chunks, category, gold_ids


def analyze(dialogue, questions, evaluation, searches):
    source_to_ids = {source: ids for source, _, ids in build_chunks(dialogue)}
    by_id = {item["id"]: item for item in questions}
    search_by_id = {item["question_id"]: item for item in searches}
    stats = defaultdict(lambda: [0, 0, 0, 0, 0])  # n, correct, present, correct&present, correct&absent
    for row in evaluation["detailed_results"]:
        question = by_id.get(row["question_id"])
        if question is None:
            continue
        gold = gold_ids(question)
        if not gold:
            continue
        retrieved = set()
        for passage in search_by_id.get(row["question_id"], {}).get("retrieved_memories", []):
            retrieved.update(source_to_ids.get(passage.splitlines()[0], []))
        present = bool(gold & retrieved)
        kind = "MC" if question.get("options") else "OE"
        for name in (kind, category(question), "ALL"):
            bucket = stats[name]
            bucket[0] += 1
            bucket[1] += row["is_correct"]
            bucket[2] += present
            bucket[3] += present and row["is_correct"]
            bucket[4] += (not present) and row["is_correct"]
    report = {}
    for name, (total, correct, present, correct_present, correct_absent) in sorted(stats.items()):
        report[name] = {"questions": total, "correct": correct,
                        "accuracy": correct / total if total else None,
                        "gold_present": present,
                        "correct_with_gold": correct_present,
                        "correct_without_gold": correct_absent}
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dialogue", type=Path, required=True)
    parser.add_argument("--qa", type=Path, required=True)
    parser.add_argument("--evaluation", type=Path, required=True)
    parser.add_argument("--search", type=Path, required=True)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    report = analyze(json.loads(args.dialogue.read_text()), json.loads(args.qa.read_text()),
                     json.loads(args.evaluation.read_text()), json.loads(args.search.read_text()))
    if args.output:
        args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(f"{'group':8} {'n':>4} {'correct':>7} {'gold':>7} {'correct+gold':>13} {'correct-gold':>13}")
    for name, row in report.items():
        print(f"{name:8} {row['questions']:4} {row['correct']:7} {row['gold_present']:7} "
              f"{row['correct_with_gold']:13} {row['correct_without_gold']:13}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
