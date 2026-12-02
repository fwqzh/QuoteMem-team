"""EverMemBench lexical arms over structural units, one reader at a time.

Three arms answer the same questions under the same model so the comparison is
matched: whole channel-day windows, four-message chunks, and the full dialogue.
Retrieval here is BM25 only and does not touch the store, which keeps the
effect of unit structure separate from the product's hybrid index.
"""

import argparse
import json
import os
import re
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
from openai import OpenAI

from examples.evermem_fullcontext import PRICES, transcript, usage_of
from examples.evermem_qa import (
    ANSWER_SYSTEM,
    JUDGE_OFFICIAL,
    JUDGE_SYSTEM,
    MC_OFFICIAL,
    OE_OFFICIAL,
    category,
    final,
    parse_choice,
    select,
)

TOKEN = re.compile(r"[a-z0-9_]+")


def units_from(dialogue, size):
    """Split each date/channel into windows (size 0) or fixed-size chunks."""
    rows = json.loads(Path(dialogue).read_text(encoding="utf-8"))
    buckets = defaultdict(list)
    for row in rows:
        date = row.get("date")
        for group, messages in (row.get("dialogues") or {}).items():
            for message in messages or []:
                buckets[(date, group)].append(message)
    units = []
    for (date, group), messages in buckets.items():
        ordered = sorted(messages, key=lambda item: item.get("message_index", 0))
        step = size or len(ordered)
        for start in range(0, len(ordered), step):
            batch = ordered[start:start + step]
            text = (f"=== {date} / {group} ===\n" +
                    "\n".join(f"{m.get('time', '')} {m.get('speaker')}: {m.get('dialogue')}" for m in batch))
            units.append(text)
    return units


def rank(units, index, query, limit):
    scores = index.get_scores(TOKEN.findall(query.lower()))
    order = np.argsort(scores)[::-1][:limit]
    return [units[position] for position in order]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dialogue", type=Path, required=True)
    parser.add_argument("--qa", type=Path, required=True)
    parser.add_argument("--unit", choices=("window", "chunk4", "chunk8", "full"), default="window")
    parser.add_argument("--top-k", type=int, default=10)
    parser.add_argument("--per-category", type=int, default=0)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--model", default="deepseek-flash")
    parser.add_argument("--reasoning-effort", choices=("low", "high", "max"), default="high")
    parser.add_argument("--answer-max-tokens", type=int, default=8192)
    parser.add_argument("--judge-max-tokens", type=int, default=2048)
    parser.add_argument("--workers", type=int, choices=range(1, 9), default=4)
    parser.add_argument("--prompt-style", choices=("official", "custom"), default="custom")
    args = parser.parse_args()

    questions = select(json.loads(args.qa.read_text(encoding="utf-8")), args.per_category)
    if args.unit == "full":
        body = transcript(args.dialogue)
        units = index = None
    else:
        units = units_from(args.dialogue, {"window": 0, "chunk4": 4, "chunk8": 8}[args.unit])
        from rank_bm25 import BM25Okapi

        index = BM25Okapi([TOKEN.findall(unit.lower()) for unit in units])

    client = OpenAI(api_key=os.environ["OPENAI_API_KEY"],
                    base_url=os.environ.get("OPENAI_BASE_URL", "https://api.deepseek.com/v1"),
                    timeout=900, max_retries=3)
    totals = defaultdict(int)

    def call(system, user, max_tokens, thinking=True):
        extra = {"extra_body": {"thinking": {"type": "enabled" if thinking else "disabled"}}}
        if thinking:
            extra["reasoning_effort"] = args.reasoning_effort
        response = client.chat.completions.create(
            model=args.model,
            messages=([{"role": "system", "content": system}] if system else []) +
                     [{"role": "user", "content": user}],
            max_tokens=max_tokens, **extra)
        for key, value in usage_of(response).items():
            totals[key] += value
        totals["calls"] += 1
        return response.choices[0].message.content or ""

    def answer_text(system, user, max_tokens):
        reply = call(system, user, max_tokens)
        if not reply.strip():
            reply = call(system, user, max_tokens, thinking=False)
        return reply

    def answer(question):
        context = body if args.unit == "full" else "\n\n".join(rank(units, index, question["Q"], args.top_k))
        options = question.get("options")
        option_text = "\n".join(f"{key}. {value}" for key, value in (options or {}).items())
        if args.prompt_style == "official":
            if options:
                reply = answer_text("", MC_OFFICIAL.format(context=context, question=question["Q"],
                                                           options=option_text), args.answer_max_tokens)
                correct = parse_choice(reply) == str(question["A"]).strip().upper()[:1]
            else:
                reply = answer_text("", OE_OFFICIAL.format(context=context, question=question["Q"]),
                                    args.answer_max_tokens)
                judged = call("", JUDGE_OFFICIAL.format(question=question["Q"], gold=question["A"],
                                                        answer=reply), args.judge_max_tokens, thinking=False)
                correct = "CORRECT" in judged.upper() and "WRONG" not in judged.upper()
        else:
            prompt = f"Question:\n{question['Q']}\n\n"
            if options:
                prompt += "Options:\n" + option_text + "\n\n"
            prompt += f"Retrieved memory:\n{context}\n\nAnswer the question."
            reply = final(answer_text(ANSWER_SYSTEM, prompt, args.answer_max_tokens))
            if options:
                correct = reply.strip().rstrip(".").upper()[:1] == str(question["A"]).strip().upper()[:1]
            else:
                judged = final(call(JUDGE_SYSTEM, f"Question:\n{question['Q']}\n\nGold Answer:\n"
                                                  f"{question['A']}\n\nAgent Answer:\n{reply}",
                                    args.judge_max_tokens, thinking=False))
                correct = "correct" in judged.lower() and "incorrect" not in judged.lower()
        return category(question), correct, reply, len(context)

    started = time.perf_counter()
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        rows = list(pool.map(answer, questions))

    by_category = defaultdict(lambda: [0, 0])
    for name, correct, _, _ in rows:
        by_category[name][1] += 1
        by_category[name][0] += correct
    hit, miss, out = totals["cached"], totals["prompt"] - totals["cached"], totals["completion"]
    cost = hit / 1e6 * PRICES["hit"] + miss / 1e6 * PRICES["miss"] + out / 1e6 * PRICES["out"]
    report = {
        "benchmark": "EverMemBench",
        "arm": f"{args.unit}_top{args.top_k}",
        "model": args.model,
        "questions": len(rows),
        "correct": sum(row[1] for row in rows),
        "accuracy": sum(row[1] for row in rows) / len(rows) if rows else None,
        "by_category": {name: {"correct": value[0], "total": value[1]}
                        for name, value in sorted(by_category.items())},
        "usage": {"calls": totals["calls"], "prompt": totals["prompt"], "cache_hit": totals["cached"],
                  "cache_miss": miss, "completion": totals["completion"]},
        "cost_usd_off_peak": round(cost, 4),
        "seconds": round(time.perf_counter() - started, 1),
        "avg_context_chars": sum(row[3] for row in rows) // max(1, len(rows)),
        "answers": [{"id": question["id"], "category": name, "correct": correct, "reply": reply}
                    for question, (name, correct, reply, _) in zip(questions, rows, strict=True)],
    }
    text = json.dumps(report, ensure_ascii=False, indent=2)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(text + "\n", encoding="utf-8")
    print(json.dumps({key: report[key] for key in ("arm", "questions", "correct", "accuracy", "usage",
                                                   "cost_usd_off_peak", "avg_context_chars")},
                     ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
