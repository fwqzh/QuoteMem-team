"""Compare structured EverMemBench retrieval at equal reader byte budgets."""

import argparse
import hashlib
import json
import re
from collections import defaultdict
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path

from examples.evermem_retrieval import category, gold_ids, message_id, recall_metrics


WORDS = re.compile(r"[a-z0-9_]+")
ARMS = ("ranked_50", "ranked_200", "adjacent", "balanced", "channel_day", "window_neighbors")
DEFAULT_EXPORT_ARM = "window_neighbors"


@dataclass(frozen=True)
class Passage:
    date: str
    channel: str
    messages: tuple

    @cached_property
    def text(self):
        start, end = self.messages[0]["message_index"], self.messages[-1]["message_index"]
        body = "\n".join(f"{row['time']} {row['speaker']}: {row['dialogue']}" for row in self.messages)
        return f"[{self.date} / {self.channel} / {start}-{end}]\n{body}"

    @cached_property
    def size(self):
        return len(self.text.encode("utf-8"))

    @cached_property
    def ids(self):
        return {message_id(self.date, self.channel, row["message_index"]) for row in self.messages}


def passage_groups(dialogue):
    days = defaultdict(list)
    for row in dialogue:
        for channel, messages in (row.get("dialogues") or {}).items():
            days[row["date"], channel].extend(messages or ())
    blocks, windows, neighbors = [], [], {}
    for (date, channel), group in sorted(days.items()):
        if not group:
            continue
        ordered = tuple(sorted(group, key=lambda row: row["message_index"]))
        windows.append(Passage(date, channel, ordered))
        start = len(blocks)
        blocks.extend(Passage(date, channel, ordered[i:i + 4]) for i in range(0, len(ordered), 4))
        stop = len(blocks)
        for i in range(start, stop):
            neighbors[i] = tuple(j for j in (i - 1, i + 1) if start <= j < stop)
    return blocks, windows, neighbors


def adjacent_order(anchors, neighbors):
    """Keep the highest-ranked anchors, then consider their adjacent evidence."""
    order = list(anchors[:10])
    for anchor in anchors:
        order.append(anchor)
        order.extend(neighbors[anchor])
    return dict.fromkeys(order)


def window_anchors(block_ranking, window_ranking, placements):
    """Rank each candidate by both its own match and that of its channel-day."""
    window_ranks = {window: position for position, window in enumerate(window_ranking, 1)}
    ranked = sorted(enumerate(block_ranking, 1), key=lambda hit: -(
        1 / (20 + hit[0]) + 1 / (20 + window_ranks[placements[hit[1]]])
    ))
    return [block for _, block in ranked[:50]]


def balanced_order(blocks, anchors, adjacent, budget):
    """Reserve two thirds of the context for independent lexical matches."""
    remaining = budget * 2 // 3
    primary = []
    for anchor in anchors:
        cost = blocks[anchor].size + (2 if primary else 0)
        if cost <= remaining:
            primary.append(anchor)
            remaining -= cost
    return dict.fromkeys([*primary, *adjacent])


def pack(passages, budget):
    selected, ids, used = [], set(), 0
    for passage in passages:
        cost = passage.size + (2 if selected else 0)
        if cost <= budget - used:
            selected.append(passage.text)
            ids.update(passage.ids)
            used += cost
    return selected, ids, used


def score(arms, questions):
    totals = defaultdict(lambda: [0, 0.0, 0, 0, 0, 0])
    for question, selections in zip(questions, arms, strict=True):
        gold = gold_ids(question)
        if not gold:
            continue
        for arm, (passages, ids, used) in selections.items():
            metrics = recall_metrics(ids, gold)
            for group in ("all", category(question)):
                values = totals[arm, group]
                for i, value in enumerate((1, metrics["recall"], metrics["any"], metrics["all"], len(passages), used)):
                    values[i] += value
    summary = defaultdict(dict)
    for (arm, group), (count, recall, any_hit, all_hit, passages, size) in totals.items():
        summary[arm][group] = {"questions": count, "recall": recall / count, "any": any_hit,
                               "all": all_hit, "mean_passages": passages / count, "mean_bytes": size / count}
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dialogue", type=Path, required=True)
    parser.add_argument("--qa", type=Path, required=True)
    parser.add_argument("--reader-bytes", type=int, default=65536)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--export-arm", nargs="?", const=DEFAULT_EXPORT_ARM, choices=ARMS,
                        help="Include this arm's passages for an answer replay; "
                             f"omitting the value selects {DEFAULT_EXPORT_ARM}, and omitting the flag "
                             "keeps the all-arm comparison only")
    args = parser.parse_args()
    if args.reader_bytes < 1 or args.output.exists():
        parser.error("Use a positive byte budget and a new output path")

    from rank_bm25 import BM25Okapi

    dialogue, qa = args.dialogue.read_bytes(), args.qa.read_bytes()
    questions = json.loads(qa)
    if len({question["id"] for question in questions}) != len(questions):
        parser.error("Question IDs must be unique")
    blocks, windows, neighbors = passage_groups(json.loads(dialogue))
    index = BM25Okapi([WORDS.findall(p.text.lower()) for p in blocks])
    window_index = BM25Okapi([WORDS.findall(p.text.lower()) for p in windows])
    window_by_source = {(window.date, window.channel): i for i, window in enumerate(windows)}
    placements = [window_by_source[block.date, block.channel] for block in blocks]

    def selections(question):
        tokens = WORDS.findall(question["Q"].lower())
        scores = index.get_scores(tokens)
        rank = sorted(range(len(scores)), key=lambda position: (-scores[position], position))[:200]
        scores = window_index.get_scores(tokens)
        windows_ranked = sorted(range(len(scores)), key=lambda position: (-scores[position], position))
        adjacent = adjacent_order(rank[:50], neighbors)
        related = adjacent_order(window_anchors(rank, windows_ranked, placements), neighbors)
        return {arm: pack((source[i] for i in order), args.reader_bytes)
                for arm, source, order in (("ranked_50", blocks, rank[:50]), ("ranked_200", blocks, rank),
                                           ("adjacent", blocks, adjacent),
                                           ("balanced", blocks, balanced_order(blocks, rank[:50], adjacent,
                                                                                args.reader_bytes)),
                                           ("channel_day", windows, windows_ranked),
                                           ("window_neighbors", blocks, related))}

    contexts = {}

    def replay():
        for question in questions:
            retrieved = selections(question)
            if args.export_arm:
                contexts[question["id"]] = retrieved[args.export_arm][0]
            yield retrieved

    report = {"qa_sha256": hashlib.sha256(qa).hexdigest(), "dialogue_sha256": hashlib.sha256(dialogue).hexdigest(),
              "questions": len(questions), "reader_bytes": args.reader_bytes, "arms": score(replay(), questions)}
    if args.export_arm:
        for question in questions:
            passages = contexts[question["id"]]
            if len("\n\n".join(passages).encode("utf-8")) > args.reader_bytes:
                parser.error("Exported passages exceed the reader byte budget")
        report.update(export_arm=args.export_arm, contexts=contexts)
    with args.output.open("x", encoding="utf-8") as output:
        json.dump(report, output, ensure_ascii=False)
        output.write("\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
