"""Measure GroupAssistBench L1 evidence recall from historical turns only."""

import argparse
import json
import re
from bisect import bisect_left
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np

from examples.groupmem import verified
from quotemem_team.search import terms


REVISION = "851911b391ac1e91a929ca709cd48da3e3576bf7"
CONTEXTS = "a2dcf72a89e34e4492a554aed5c47cd5930ebe08"
ITEMS = "bf0e94fbf71a59682c1259ec9882a473f1d6d560"
ANCHOR = re.compile(r"#(\d+)")
LIMIT = 10


def dialogue_turns(rows):
    texts = defaultdict(list)
    for turn, _, utterance in rows:
        texts[turn].append(utterance)
    return [(turn, sorted(terms(" ".join(texts[turn])))) for turn in sorted(texts)]


def neighboring_turns(primary, history_length):
    ordered = list(primary[:LIMIT // 2])
    for turn in primary:
        ordered.extend(i for i in (turn, turn - 1, turn + 1) if 0 <= i < history_length)
    return list(dict.fromkeys(ordered))[:LIMIT]


def evaluate(contexts, cases):
    from rank_bm25 import BM25Okapi

    by_group = defaultdict(list)
    for case in cases:
        if case["kind"] == "L1":
            by_group[str(case["group"])].append(case)
    development = set(sorted(contexts)[:12])
    totals = defaultdict(Counter)
    excluded = defaultdict(int)
    for room, questions in by_group.items():
        turns = dialogue_turns(contexts[room])
        positions = {message: index for index, (message, _) in enumerate(turns)}
        numbers, documents = zip(*turns, strict=True)
        vocabulary = [set(document) for document in documents]
        split = "development" if room in development else "held_out"
        last_cut, index = None, None
        for case in sorted(questions, key=lambda row: row["cut_idx"]):
            stop = bisect_left(numbers, case["cut_idx"])
            if stop != last_cut:
                index = BM25Okapi(documents[:stop]) if stop else None
                last_cut = stop
            query = terms(case["query"])
            if not index:
                excluded["empty_history"] += 1
                continue
            lexical = index.get_scores(sorted(query))
            overlap = np.fromiter((len(query & doc) for doc in vocabulary[:stop]), dtype=int, count=stop)
            ranked = np.argsort(-lexical, kind="stable")[:LIMIT].tolist()
            selections = {
                "recent": range(stop - 1, max(-1, stop - LIMIT - 1), -1),
                "term_overlap": np.argsort(-overlap, kind="stable")[:LIMIT],
                "message_bm25": ranked,
                "bm25_with_neighbors": neighboring_turns(ranked, stop),
            }

            gold = {int(anchor) for atom in case["gt_atoms"] or () for anchor in ANCHOR.findall(atom)}
            if not gold or any(positions.get(turn, stop) >= stop for turn in gold):
                excluded["unavailable_anchors"] += 1
                continue
            distractors = {int(anchor) for atom in case.get("distractor_atoms") or ()
                           for anchor in ANCHOR.findall(atom)} - gold
            distractors = {turn for turn in distractors if positions.get(turn, stop) < stop}
            for arm, indices in selections.items():
                retrieved = {numbers[i] for i in indices}
                overlap = len(gold & retrieved)
                for bucket in ("all", split, f"{split}/{case['difficulty']}"):
                    values = totals[(arm, bucket)]
                    values["questions"] += 1
                    values["any"] += bool(overlap)
                    values["all"] += gold <= retrieved
                    values["recall_sum"] += overlap / len(gold)
                    values["has_distractor_labels"] += bool(distractors)
                    values["only_distractor"] += not overlap and bool(distractors & retrieved)

    summary = defaultdict(dict)
    for (arm, bucket), values in totals.items():
        recall = values.pop("recall_sum")
        summary[arm][bucket] = {**values, "mean_recall": recall / values["questions"]}
    return {"revision": REVISION, "groups": len(contexts), "questions": sum(map(len, by_group.values())),
            "top_turns": LIMIT, "excluded": excluded, "arms": summary}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset-dir", type=Path, required=True, help="Path to the pinned dataset directory")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.output.exists():
        parser.error("Use a new output path")
    contexts = json.loads(verified(args.dataset_dir / "contexts.json", CONTEXTS))
    cases = [json.loads(line) for line in verified(args.dataset_dir / "items.jsonl", ITEMS).splitlines() if line]
    report = evaluate(contexts, cases)
    with args.output.open("x", encoding="utf-8") as out:
        json.dump(report, out, ensure_ascii=False, indent=2)
        out.write("\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
