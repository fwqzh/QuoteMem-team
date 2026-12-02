"""Compare evidence-recall strategies offline, with no model calls.

Every EverMemBench question carries the gold message set in ``R``. That makes
retrieval quality measurable without an answer model, which is what this lab
does: rank units under several structural strategies and report message-level
recall, any-evidence, and all-evidence at a fixed passage budget.

The point is to find, before paying for a reader, which structural expansion
moves gold evidence into the context: larger chunks, neighbouring chunks, a
whole day/channel window, or rank fusion with a local dense index.
"""

import argparse
import json
import re
from collections import defaultdict
from pathlib import Path

import numpy as np

TOKEN = re.compile(r"[a-z0-9_]+")


def tokens(text):
    return TOKEN.findall(text.lower())


def message_id(date, group, index):
    return f"{date}|{group}|{index}"


def load(dialogue_path, qa_path):
    dialogue = json.loads(Path(dialogue_path).read_text(encoding="utf-8"))
    questions = json.loads(Path(qa_path).read_text(encoding="utf-8"))
    messages = []
    for row in dialogue:
        date = row.get("date")
        for group, entries in (row.get("dialogues") or {}).items():
            if not entries:
                continue
            for entry in sorted(entries, key=lambda item: item["message_index"]):
                message = {
                    "id": message_id(date, group, entry["message_index"]),
                    "date": date,
                    "group": group,
                    "index": entry["message_index"],
                    "time": entry.get("time", ""),
                    "speaker": entry.get("speaker", ""),
                    "text": entry.get("dialogue", ""),
                }
                message["ids"] = {message["id"]}
                messages.append(message)
    return messages, questions


def gold_ids(question):
    result = set()
    for reference in question.get("R") or []:
        raw = str(reference.get("message_index", ""))
        numbers = set()
        for part in re.split(r",\s*", raw.strip()):
            if not part:
                continue
            if "-" in part:
                start, end = part.split("-", 1)
                numbers.update(range(int(start), int(end) + 1))
            else:
                numbers.add(int(part))
        for number in numbers:
            result.add(message_id(reference["date"], reference["group"], number))
    return result


def chunks(messages, size):
    """Group consecutive messages per (date, group) into fixed-size units."""
    buckets = defaultdict(list)
    for message in messages:
        buckets[(message["date"], message["group"])].append(message)
    units = []
    for (date, group), entries in buckets.items():
        entries.sort(key=lambda item: item["index"])
        for start in range(0, len(entries), size):
            batch = entries[start:start + size]
            units.append({
                "date": date, "group": group, "position": start // size,
                "ids": {message["id"] for message in batch},
                "text": "\n".join(f"{m['time']} {m['speaker']}: {m['text']}" for m in batch),
            })
    return units


def windows(messages):
    """One unit per (date, group): the whole channel-day transcript."""
    buckets = defaultdict(list)
    for message in messages:
        buckets[(message["date"], message["group"])].append(message)
    units = []
    for (date, group), entries in buckets.items():
        entries.sort(key=lambda item: item["index"])
        units.append({
            "date": date, "group": group, "position": 0,
            "ids": {message["id"] for message in entries},
            "text": "\n".join(f"{m['time']} {m['speaker']}: {m['text']}" for m in entries),
        })
    return units


def expand_neighbours(units, ranked, depth):
    """Add the chunks adjacent in the same date/channel to the ranked hits."""
    by_key = defaultdict(list)
    for unit in units:
        by_key[(unit["date"], unit["group"])].append(unit)
    for entries in by_key.values():
        entries.sort(key=lambda item: item["position"])
    chosen, seen = [], set()
    for unit in ranked:
        neighbours = by_key[(unit["date"], unit["group"])]
        start = unit["position"] - depth
        for offset in range(max(0, start), min(len(neighbours), unit["position"] + depth + 1)):
            candidate = neighbours[offset]
            if id(candidate) in seen:
                continue
            seen.add(id(candidate))
            chosen.append(candidate)
    return chosen


class Bm25:
    def __init__(self, units):
        from rank_bm25 import BM25Okapi

        self.units = units
        self.index = BM25Okapi([tokens(unit["text"]) for unit in units]) if units else None

    def rank(self, query, limit=50):
        if self.index is None:
            return []
        scores = self.index.get_scores(tokens(query))
        order = np.argsort(scores)[::-1][:limit]
        return [self.units[position] for position in order]


class Dense:
    def __init__(self, units, model):
        from fastembed import TextEmbedding

        self.units = units
        self.model = TextEmbedding(model)
        matrix = np.asarray(list(self.model.passage_embed([unit["text"] for unit in units])), dtype=np.float32)
        norms = np.linalg.norm(matrix, axis=1, keepdims=True)
        self.matrix = matrix / np.maximum(norms, 1e-9)

    def rank(self, query, limit=50):
        vector = np.asarray(list(self.model.query_embed([query]))[0], dtype=np.float32)
        scores = self.matrix @ (vector / max(float(np.linalg.norm(vector)), 1e-9))
        order = np.argsort(scores)[::-1][:limit]
        return [self.units[position] for position in order]


def rrf(rankings, limit=50, constant=60):
    scores = defaultdict(float)
    lookup = {}
    for ranking in rankings:
        for position, unit in enumerate(ranking):
            key = id(unit)
            lookup[key] = unit
            scores[key] += 1.0 / (constant + position + 1)
    ordered = sorted(scores, key=scores.get, reverse=True)[:limit]
    return [lookup[key] for key in ordered]


def metrics(retrieved_ids, gold):
    if not gold:
        return None
    overlap = len(retrieved_ids & gold)
    return {"recall": overlap / len(gold), "any": bool(overlap), "all": gold <= retrieved_ids}


def summarise(rows):
    rows = [row for row in rows if row]
    if not rows:
        return {}
    return {
        "questions": len(rows),
        "recall": round(sum(row["recall"] for row in rows) / len(rows), 4),
        "any": round(sum(row["any"] for row in rows) / len(rows), 4),
        "all": round(sum(row["all"] for row in rows) / len(rows), 4),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dialogue", type=Path, required=True)
    parser.add_argument("--qa", type=Path, required=True)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--k", type=int, nargs="+", default=[10, 20, 50])
    parser.add_argument("--dense-model", default="BAAI/bge-small-en-v1.5")
    parser.add_argument("--dense-limit", type=int, default=0, help="Only rank this many questions densely")
    args = parser.parse_args()

    messages, questions = load(args.dialogue, args.qa)
    print(f"{len(messages)} messages, {len(questions)} questions", flush=True)

    units4 = chunks(messages, 4)
    units8 = chunks(messages, 8)
    unit_windows = windows(messages)
    bm25_messages = Bm25(messages)
    bm25_4 = Bm25(units4)
    bm25_8 = Bm25(units8)
    bm25_windows = Bm25(unit_windows)
    dense_4 = Dense(units4, args.dense_model) if args.dense_limit else None

    strategies = {
        "bm25_messages": lambda query, k: bm25_messages.rank(query, k),
        "bm25_chunk4": lambda query, k: bm25_4.rank(query, k),
        "bm25_chunk8": lambda query, k: bm25_8.rank(query, k),
        "bm25_chunk4_plus_neighbours": lambda query, k: expand_neighbours(units4, bm25_4.rank(query, k), 1),
        "bm25_windows": lambda query, k: bm25_windows.rank(query, k),
    }
    if dense_4 is not None:
        strategies["rrf_chunk4_dense"] = lambda query, k: rrf([bm25_4.rank(query, 50), dense_4.rank(query, 50)], k)
        strategies["dense_chunk4"] = lambda query, k: dense_4.rank(query, k)

    results = {}
    for limit in args.k:
        per_strategy = defaultdict(list)
        chars = defaultdict(int)
        for position, question in enumerate(questions):
            gold = gold_ids(question)
            if not gold:
                continue
            for name, run in strategies.items():
                if name == "rrf_chunk4_dense" and args.dense_limit and position >= args.dense_limit:
                    continue
                if name == "dense_chunk4" and args.dense_limit and position >= args.dense_limit:
                    continue
                hits = run(question["Q"], limit)
                ids = set()
                for unit in hits:
                    ids |= unit["ids"]
                chars[name] += sum(len(unit["text"]) for unit in hits)
                per_strategy[name].append(metrics(ids, gold))
        results[str(limit)] = {name: summarise(rows) for name, rows in per_strategy.items()}
        for name, summary in results[str(limit)].items():
            summary["avg_chars"] = chars[name] // max(1, summary.get("questions", 1))

    for limit, table in results.items():
        print(f"\n== top {limit} ==")
        for name, summary in sorted(table.items()):
            print(f"{name:30s} recall {summary['recall']:.4f}  any {summary['any']:.4f}  "
                  f"all {summary['all']:.4f}  chars {summary['avg_chars']}")

    if args.output:
        args.output.write_text(json.dumps({"dialogue": str(args.dialogue), "qa": str(args.qa),
                                           "dense_model": args.dense_model if dense_4 else None,
                                           "results": results}, indent=2) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
