"""Grade Team's GroupMemBench passage export with the upstream QA loop."""

import argparse
import json
import shutil
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory

from examples.groupmem import REVISION, questions, verified


UPSTREAM = {
    "llm_utils.py": "2f064a426eec0bf0be39e934b717d930d83d646a",
    "baselines/rag_common/eval_lib.py": "92de15c0369645dcd702027e749252193e83b891",
    "baselines/__init__.py": "e69de29bb2d1d6434b8b29ae775ad8c2e48c5391",
    "baselines/rag_common/__init__.py": "e69de29bb2d1d6434b8b29ae775ad8c2e48c5391",
    "prompts/hipporag_agent_system.txt": "4d625bdf742513933360417f4a52d97dd38241fc",
    "prompts/hipporag_judge_system.txt": "d74e580477b6753d0af86b545b28de4f4fabe293",
}


def parse_categories(tokens):
    """Parse comma-separated ``prefix``/``prefix:N`` tokens in user order."""
    if not tokens:
        return {}, []
    if isinstance(tokens, str):
        tokens = tokens.split(",")
    wanted, order = {}, []
    for token in tokens:
        prefix, separator, count = token.partition(":")
        prefix = prefix.strip()
        if not prefix:
            raise ValueError("Category prefix cannot be empty")
        if separator:
            try:
                limit = int(count)
            except ValueError:
                raise ValueError(f"Category count for {prefix!r} must be an integer") from None
            if limit < 0:
                raise ValueError(f"Category count for {prefix!r} cannot be negative")
        else:
            limit = None
        if prefix in wanted:
            raise ValueError(f"Category prefix {prefix!r} was listed twice")
        wanted[prefix] = limit
        order.append(prefix)
    return wanted, order


def prepare_replay(dataset, bundle, arm, categories=None, wanted_ids=None, *, top_k=10):
    if not isinstance(bundle, dict):
        raise ValueError("Passage export must be a JSON object")
    if bundle.get("revision") != REVISION or bundle.get("metric") != "groupmembench_ranked_passages_v1":
        raise ValueError("Expected a passage export from the pinned GroupMemBench revision")
    if categories and wanted_ids:
        raise ValueError("Use either --categories or --ids, not both")
    if not bundle.get("domain"):
        raise ValueError("Passage export is missing its domain")
    cases = list(questions(dataset, bundle["domain"], bundle.get("per_type")))
    subset = bool(categories or wanted_ids)
    counts = None
    if wanted_ids:
        by_id = {case.case_id: case for case in cases}
        unknown = sorted(set(wanted_ids) - set(by_id))
        if unknown:
            shown = ", ".join(unknown[:10])
            raise ValueError(f"Unknown case IDs ({len(unknown)}): {shown}")
        cases = [case for case in cases if case.case_id in wanted_ids]
    elif categories:
        # Each entry is a category prefix, optionally "prefix:N" for the first N cases.
        wanted, order = parse_categories(categories)
        selected, counts = [], {prefix: 0 for prefix in order}
        for case in cases:
            prefix = case.case_id.rsplit("_", 1)[0]
            if prefix in wanted and counts[prefix] < (wanted[prefix] if wanted[prefix] is not None else 10 ** 9):
                selected.append(case)
                counts[prefix] += 1
        missing = [prefix for prefix in order if counts[prefix] == 0]
        if missing:
            raise ValueError(f"No questions matched category prefix(es): {', '.join(missing)}")
        cases = selected
    if not cases:
        raise ValueError("No questions selected")
    contexts = bundle.get(arm)
    if not isinstance(contexts, dict):
        raise ValueError(f"Bundle has no passage arm named {arm!r}")
    ids = {case.case_id for case in cases}
    if not subset:
        # Without --ids/--categories the old strict contract applies: the arm
        # must match the pinned questions exactly, with no extra IDs.
        if bundle.get("question_count") != len(cases) or set(contexts) != ids:
            raise ValueError("Passage export coverage does not match the pinned questions")
    elif not ids <= set(contexts):
        raise ValueError("Passage export coverage does not match the selected subset")
    messages = []
    records = []
    lookup = {}
    for case in cases:
        passages = contexts[case.case_id]
        if not isinstance(passages, list) or len(passages) > top_k or any(not isinstance(text, str) for text in passages):
            limit = "ten" if top_k == 10 else str(top_k)
            raise ValueError(f"Expected no more than {limit} text passages per question")
        question = case.query.partition(": ")[2]
        query = f"{case.asker} {question}" if case.asker else question
        records.append({"id": case.case_id, "question": question, "answer": case.answer,
                        "asking_user_id": case.asker})
        if query in lookup:
            if [messages[i]["text"] for i in lookup[query]] != passages:
                raise ValueError("An identical query was exported with inconsistent passages")
            continue
        lookup[query] = list(range(len(messages), len(messages) + len(passages)))
        messages.extend({"text": text} for text in passages)
    return records, messages, lookup


def call_replay_chat(chat, client, model, system, user, upstream_limit, answer_limit, judge_limit, *, dashscope=False):
    # The verified upstream loop uses 512 for answers and 256 for verdicts.
    answering = upstream_limit == 512
    limit = answer_limit if answering else judge_limit
    messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
    if not model.startswith("deepseek-"):
        return chat(client, model=model, messages=messages, max_tokens=limit, temperature=0)

    def thinking(enabled):
        if dashscope:
            return {"enable_thinking": enabled}
        return {"thinking": {"type": "enabled" if enabled else "disabled"}}

    extra = {"extra_body": thinking(answering)}
    if answering:
        extra["reasoning_effort"] = "high"
    reply = chat(client, model=model, messages=messages, max_tokens=limit, temperature=0, **extra)
    if answering and not reply.strip():
        return chat(client, model=model, messages=messages, max_tokens=limit, temperature=0,
                    extra_body=thinking(False))
    return reply


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset-dir", type=Path, required=True)
    parser.add_argument("--upstream", type=Path, required=True, help="Pinned GroupMemBench checkout with baseline sources")
    parser.add_argument("--contexts", type=Path, required=True)
    parser.add_argument("--arm", required=True)
    parser.add_argument("--output", type=Path, required=True, help="Output JSONL in upstream format")
    parser.add_argument("--provider", choices=("openai", "azure_openai", "dashscope"), default="openai")
    parser.add_argument("--agent-model", default="gpt-5")
    parser.add_argument("--judge-model", default="gpt-5")
    parser.add_argument("--answer-max-tokens", type=int,
                        help="Completion budget for the answering agent; reasoning models need room for both")
    parser.add_argument("--judge-max-tokens", type=int)
    parser.add_argument("--top-k", type=int, metavar="1–34", default=10,
                        help="Passage limit for a replay arm, including any source windows")
    parser.add_argument("--workers", type=int, choices=range(1, 9), default=1)
    parser.add_argument("--categories",
                        help="Comma-separated category prefixes to judge, optionally prefix:N "
                             "(e.g. knowledge_update,term_ambiguity:7)")
    parser.add_argument("--ids", type=Path, help="File with one case_id per line; judges exactly those cases")
    args = parser.parse_args()
    if args.output.exists():
        parser.error("--output must be a new file")
    if args.categories and args.ids:
        parser.error("Use either --categories or --ids, not both")
    if any(limit is not None and limit < 1 for limit in (args.answer_max_tokens, args.judge_max_tokens)):
        parser.error("Completion budgets must be positive")
    if not 1 <= args.top_k <= 34:
        parser.error("--top-k must be between 1 and 34")
    answer_limit = args.answer_max_tokens or (8192 if args.agent_model.startswith("deepseek-") else 2048)
    judge_limit = args.judge_max_tokens or (2048 if args.judge_model.startswith("deepseek-") else 256)

    sources = {name: verified(args.upstream / name, blob) for name, blob in UPSTREAM.items()}
    bundle = json.loads(args.contexts.read_text(encoding="utf-8"))
    wanted_ids = None
    if args.ids:
        try:
            wanted_ids = {line.strip() for line in args.ids.read_text(encoding="utf-8").splitlines()
                          if line.strip()}
        except OSError as error:
            parser.error(f"Cannot read --ids file: {error}")
        if not wanted_ids:
            parser.error("--ids file is empty")
    categories = [token.strip() for token in args.categories.split(",")] if args.categories else None
    try:
        records, messages, lookup = prepare_replay(args.dataset_dir, bundle, args.arm,
                                                   categories, wanted_ids=wanted_ids, top_k=args.top_k)
    except ValueError as error:
        parser.error(str(error))
    sys.path.insert(0, str(args.upstream.resolve()))
    from baselines.rag_common import eval_lib
    from baselines.rag_common.eval_lib import run_qa
    from llm_utils import chat_completion_text, create_chat_client

    def call_chat(client, model, system_prompt, user_prompt, max_tokens):
        return call_replay_chat(chat_completion_text, client, model, system_prompt, user_prompt, max_tokens,
                                answer_limit, judge_limit, dashscope=args.provider == "dashscope")

    # The upstream loop hard-codes 512 tokens for the answer. Reasoning models can
    # spend that budget before emitting their Final line, so give the agent room.
    eval_lib.call_chat = call_chat

    client_options = ({"provider": "openai", "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1"}
                      if args.provider == "dashscope" else {"provider": args.provider})
    with create_chat_client(**client_options) as client:
        def grade(batch, path):
            return run_qa(
                questions=batch, messages=messages, retrieve=lambda query, k: lookup[query][:k],
                top_k=args.top_k, client=client, agent_model=args.agent_model, judge_model=args.judge_model,
                agent_system=sources["prompts/hipporag_agent_system.txt"].decode().strip(),
                judge_system=sources["prompts/hipporag_judge_system.txt"].decode().strip(),
                output_jsonl=str(path), format_passage=lambda passage: passage["text"],
            )

        if args.workers == 1:
            correct, total = grade(records, args.output)
        else:
            width = (len(records) + args.workers - 1) // args.workers
            batches = [records[i:i + width] for i in range(0, len(records), width)]
            with TemporaryDirectory(prefix="team-groupmem-judge-") as folder, ThreadPoolExecutor(args.workers) as pool:
                files = [Path(folder) / f"{i}.jsonl" for i in range(len(batches))]
                correct, total = [sum(counts) for counts in zip(*pool.map(grade, batches, files), strict=True)]
                args.output.parent.mkdir(parents=True, exist_ok=True)
                with args.output.open("xb") as output:
                    for file in files:
                        with file.open("rb") as source:
                            shutil.copyfileobj(source, output)
    print(json.dumps({"benchmark": "GroupMemBench", "source_revision": REVISION, "domain": bundle["domain"],
                      "arm": args.arm, "agent_model": args.agent_model, "judge_model": args.judge_model,
                      "top_k": args.top_k,
                      "answer_max_tokens": answer_limit, "judge_max_tokens": judge_limit,
                      "metric": "upstream_binary_accuracy", "correct": correct, "total": total,
                      "accuracy": correct / total}, ensure_ascii=False))
    return int(total != len(records))


if __name__ == "__main__":
    raise SystemExit(main())
