"""Answer EverMemBench from the full dialogue, with no retrieval.

One topic is ~760K tokens, so it fits a 1M-token reader. This arm exists to
answer one question the published baseline cannot: with the same reader and
the same judge, does ten-passage retrieval beat reading everything?

The transcript is the stable prefix of every request, which lets the provider
reuse its context cache across questions. Usage and an off-peak cost estimate
are written next to the accuracy so a run is comparable on price as well.
"""

import argparse
import json
import os
import re
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from openai import OpenAI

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

# deepseek-flash list prices per 1M tokens, off-peak. Peak doubles the input
# miss and output rows and leaves the cache-hit row unchanged at half of peak.
PRICES = {"miss": 0.15, "hit": 0.003, "out": 0.6}


def transcript(path):
    rows = json.loads(Path(path).read_text(encoding="utf-8"))
    lines = []
    for row in rows:
        date = row.get("date")
        for group, messages in (row.get("dialogues") or {}).items():
            if not messages:
                continue
            lines.append(f"=== {date} / {group} ===")
            for message in messages:
                lines.append(f"{message.get('time', '')} {message.get('speaker')}: {message.get('dialogue')}")
    return "\n".join(lines)


def usage_of(response):
    data = response.usage
    details = getattr(data, "prompt_tokens_details", None)
    cached = getattr(data, "prompt_cache_hit_tokens", None)
    if cached is None and details is not None:
        cached = getattr(details, "cached_tokens", 0)
    return {"prompt": data.prompt_tokens, "cached": int(cached or 0), "completion": data.completion_tokens}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dialogue", type=Path, required=True)
    parser.add_argument("--qa", type=Path, required=True)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--per-category", type=int, default=0)
    parser.add_argument("--model", default=os.environ.get("EVERMEM_MODEL", "deepseek-flash"))
    parser.add_argument("--workers", type=int, choices=range(1, 9), default=2)
    parser.add_argument("--prompt-style", choices=("official", "custom"), default="custom")
    parser.add_argument("--reasoning-effort", choices=("low", "high", "max"), default="high")
    parser.add_argument("--answer-max-tokens", type=int, default=8192,
                        help="Thinking models need room for reasoning plus content")
    parser.add_argument("--judge-max-tokens", type=int, default=2048)
    parser.add_argument("--max-context-tokens", type=int, default=1000000)
    args = parser.parse_args()

    body = transcript(args.dialogue)
    estimated = len(body) // 4
    if estimated > args.max_context_tokens:
        raise SystemExit(f"Transcript is about {estimated} tokens, over the {args.max_context_tokens} cap")

    questions = select(json.loads(args.qa.read_text(encoding="utf-8")), args.per_category)
    client = OpenAI(
        api_key=os.environ["OPENAI_API_KEY"],
        base_url=os.environ.get("OPENAI_BASE_URL", "https://api.deepseek.com/v1"),
        timeout=900,
        max_retries=3,
    )
    totals = defaultdict(int)

    def call(system, user, max_tokens, thinking=True):
        started = time.perf_counter()
        messages = ([{"role": "system", "content": system}] if system else []) + [
            {"role": "user", "content": user}
        ]
        extra = {"extra_body": {"thinking": {"type": "enabled" if thinking else "disabled"}}}
        if thinking:
            extra["reasoning_effort"] = args.reasoning_effort
        response = client.chat.completions.create(
            model=args.model, messages=messages, max_tokens=max_tokens, **extra
        )
        for key, value in usage_of(response).items():
            totals[key] += value
        totals["calls"] += 1
        return response.choices[0].message.content or "", time.perf_counter() - started

    def answer_text(system, user, max_tokens):
        reply, seconds = call(system, user, max_tokens)
        if not reply.strip():
            retry, extra_seconds = call(system, user, max_tokens, thinking=False)
            return retry, seconds + extra_seconds
        return reply, seconds

    def answer(question):
        options = question.get("options")
        option_text = "\n".join(f"{key}. {value}" for key, value in (options or {}).items())
        if args.prompt_style == "official":
            if options:
                reply, seconds = answer_text("", MC_OFFICIAL.format(context=body, question=question["Q"],
                                                                    options=option_text), args.answer_max_tokens)
                correct = parse_choice(reply) == str(question["A"]).strip().upper()[:1]
            else:
                reply, seconds = answer_text("", OE_OFFICIAL.format(context=body, question=question["Q"]),
                                             args.answer_max_tokens)
                judged, judge_seconds = call("", JUDGE_OFFICIAL.format(
                    question=question["Q"], gold=question["A"], answer=reply),
                    args.judge_max_tokens, thinking=False)
                seconds += judge_seconds
                correct = "CORRECT" in judged.upper() and "WRONG" not in judged.upper()
        else:
            prompt = f"[FULL DIALOGUE]\n{body}\n\n[QUESTION]\n{question['Q']}\n"
            if options:
                prompt += f"\n[OPTIONS]\n{option_text}\n"
            prompt += "\nAnswer the question."
            raw, seconds = answer_text(ANSWER_SYSTEM, prompt, args.answer_max_tokens)
            reply = final(raw)
            if options:
                correct = reply.strip().rstrip(".").upper()[:1] == str(question["A"]).strip().upper()[:1]
            else:
                judged, judge_seconds = call(JUDGE_SYSTEM, f"Question:\n{question['Q']}\n\nGold Answer:\n"
                                                           f"{question['A']}\n\nAgent Answer:\n{reply}",
                                            args.judge_max_tokens, thinking=False)
                seconds += judge_seconds
                correct = "correct" in final(judged).lower() and "incorrect" not in final(judged).lower()
        return category(question), correct, reply, seconds

    # One warm-up request pays the cache write once, so the parallel workers
    # below can read the cached transcript instead of each writing it.
    started = time.perf_counter()
    call(ANSWER_SYSTEM, f"[FULL DIALOGUE]\n{body}\n\n[QUESTION]\nSay OK.\n\nAnswer the question.",
         args.answer_max_tokens)
    warmup_seconds = time.perf_counter() - started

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
        "arm": f"full_context_{args.prompt_style}",
        "model": args.model,
        "dialogue": str(args.dialogue),
        "estimated_transcript_tokens": estimated,
        "questions": len(rows),
        "correct": sum(correct for _, correct, _, _ in rows),
        "accuracy": sum(correct for _, correct, _, _ in rows) / len(rows) if rows else None,
        "by_category": {name: {"correct": value[0], "total": value[1]}
                        for name, value in sorted(by_category.items())},
        "usage": {"calls": totals["calls"], "prompt": totals["prompt"], "cache_hit": totals["cached"],
                  "cache_miss": miss, "completion": totals["completion"]},
        "cost_usd_off_peak": round(cost, 4),
        "seconds": {"warmup": round(warmup_seconds, 1),
                    "median_answer": round(sorted(row[3] for row in rows)[len(rows) // 2], 1) if rows else None},
        "answers": [{"id": question["id"], "category": name, "correct": correct, "reply": reply}
                    for question, (name, correct, reply, _) in zip(questions, rows, strict=True)],
    }
    text = json.dumps(report, ensure_ascii=False, indent=2)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(text + "\n", encoding="utf-8")
    print(json.dumps({key: report[key] for key in ("benchmark", "arm", "model", "questions", "correct",
                                                   "accuracy", "usage", "cost_usd_off_peak", "seconds")},
                     ensure_ascii=False))
    print(json.dumps(report["by_category"], ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
