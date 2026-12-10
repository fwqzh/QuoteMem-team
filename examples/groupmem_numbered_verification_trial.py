"""Retry incomplete candidate verification packets using numbered answer statements."""

import argparse
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import closing
from decimal import Decimal
import fcntl
import json
from pathlib import Path
import re
import sys

import httpx

from examples.groupmem_candidate_verification import Assessment, choose
from examples.groupmem_candidate_verification_trial import prepare, read
from examples.groupmem_numbered_verification import NUMBERED_SYSTEM, numbered_request, parse_numbered
from quotemem_team.store import digest


CAP = Decimal("4")
TOTAL = Decimal("600")


def replay(assets, old, output, key_file, workers):
    from compare import load_stream, pair_metrics, sha, write
    import paired as engine

    provider, _, _, tasks, _, packets, _ = prepare(assets, old, engine)
    original = read(old / "audit.json")
    for filename, expected in original["sha256"].items():
        assert sha(old / filename) == expected
    frozen = {row["case"]: row for row in load_stream(old / "pairs.jsonl")}
    assert len(frozen) == len(tasks) == original["complete"] == original["expected"]
    jobs = {}
    for case in sorted(frozen):
        for label, value in sorted(frozen[case]["assessments"].items()):
            if value is None:
                question = tasks[case]
                packet = packets[case]
                answer = packet["candidates"][label]
                text = numbered_request(question["question"], question["asking_user_id"], answer, packet["evidence"])
                jobs[f"{case}/{label}"] = (case, label, answer, text)
    prior = Decimal(original["cumulative_upper_cny"])
    assert prior + CAP <= TOTAL
    protocol = {
        "inputs": original["sha256"], "model": provider.MODEL, "prior_cny": str(prior), "cap_cny": str(CAP),
        "pending": {key: digest(row[-1]) for key, row in jobs.items()},
        "selection": "retry only invalid independent assessments; reuse all original direct choices and grades",
        "numbered_system": digest(NUMBERED_SYSTEM), "script": sha(Path(__file__)),
        "validator": sha(Path("examples/groupmem_numbered_verification.py")),
    }
    engine.freeze(output / "protocol.json", protocol)
    print(f"Replaying invalid packets only, {len(jobs)} candidates.", flush=True)
    path = output / "requests.jsonl"
    rows = load_stream(path) if path.exists() else []
    completed = {row["id"]: row for row in rows}
    assert len(rows) == len(completed) and completed.keys() <= jobs.keys()
    provider.CAP = int(CAP * engine.UNITS)
    if key_file:
        key = re.search(r"\bsk-[A-Za-z0-9_.-]{12,}", key_file.read_text())
        if key is None:
            raise ValueError("Benchmark credential file has no usable key")
        meter = provider.Meter(output / "cost.jsonl")
        with (closing(meter.ledger), path.open("a") as out,
              httpx.Client(headers={"Authorization": "Bearer " + key.group()},
                           timeout=httpx.Timeout(100, connect=12), follow_redirects=False) as http):
            evaluator = provider.Evaluator(http, meter, {}, {})

            def retry(key):
                case, label, _, text = jobs[key]
                reply, end = evaluator.call(case, "numbered_" + label, NUMBERED_SYSTEM, text,
                                            thinking=False, limit=2600)
                return {"id": key, "reply": reply, "end": end, "prompt_sha256": digest(text)}

            with ThreadPoolExecutor(max_workers=workers) as pool:
                futures = [pool.submit(retry, key) for key in jobs.keys() - completed.keys()]
                for future in as_completed(futures):
                    row = future.result()
                    provider.write_row(out, row)
                    completed[row["id"]] = row
                    if len(completed) % 16 == 0 or len(completed) == len(jobs):
                        print(f"Scored {len(completed)}/{len(jobs)} retries, upper CNY {meter.spent/engine.UNITS:.4f}.",
                              flush=True)
    assert completed.keys() == jobs.keys()
    new_assessments = {}
    for key, row in completed.items():
        case, label, answer, text = jobs[key]
        assert digest(text) == row["prompt_sha256"] == protocol["pending"][key]
        result = parse_numbered(row["reply"], answer, packets[case]["sources"]) if row["end"] != "length" else None
        new_assessments[case, label] = result
    groups = defaultdict(list)
    for case, case_row in frozen.items():
        assessments = {
            label: Assessment(assessment["verdict"], tuple(map(tuple, assessment["witnesses"])))
            if assessment else new_assessments[case, label]
            for label, assessment in case_row["assessments"].items()
        }
        fallback = case_row["default"]
        grades = case_row["grades"]
        direct = case_row["arms"]["direct"]["correct"]
        repaired = grades[choose(assessments, fallback)]
        strict = grades[choose(assessments, fallback, require_refutation=True)]
        row = (case_row["baseline_correct"], direct, case_row["arms"]["independent"]["correct"], repaired, strict)
        groups["all"].append(row)
        groups[case_row["category"]].append(row)
    ledger = load_stream(output / "cost.jsonl")
    reserves = {row["request"]: row["reserve"] for row in ledger if row["event"] == "reserve"}
    settled = {row["request"]: row["cost_half_micro_cny"] for row in ledger if row["event"] == "settle"}
    assert reserves.keys() == settled.keys() and len(ledger) == 2 * len(reserves)
    assert all(0 <= value <= reserves[key] for key, value in settled.items())
    used = Decimal(sum(settled.values())) / engine.UNITS
    assert used <= CAP and prior + used <= TOTAL
    modes = ("baseline", "direct", "initial_independent", "repaired", "repaired_refutation")
    scores = {group: {"n": len(rows), **dict(zip(modes, map(sum, zip(*rows, strict=True)), strict=True)),
                      "repaired_vs_direct": pair_metrics([(row[1], row[3]) for row in rows]),
                      "repaired_vs_initial": pair_metrics([(row[2], row[3]) for row in rows])}
              for group, rows in groups.items()}
    report = {
        "attempted": len(jobs), "validated": sum(result is not None for result in new_assessments.values()),
        "groups": scores, "requests": len(settled), "run_upper_cny": str(used),
        "cumulative_upper_cny": str(prior + used), "remaining_cny": str(TOTAL - prior - used),
        "hashes": {name: sha(output / name) for name in ("protocol.json", "requests.jsonl", "cost.jsonl")},
    }
    write(output / "audit.json", report)
    print(json.dumps(report, indent=2), flush=True)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--assets", type=Path, required=True)
    cli.add_argument("--original", type=Path, required=True)
    cli.add_argument("--output", type=Path, required=True)
    cli.add_argument("--key-file", type=Path)
    cli.add_argument("--workers", type=int, default=12, choices=range(1, 25))
    args = cli.parse_args()
    assets, original, output = args.assets.resolve(), args.original.resolve(), args.output.resolve()
    sys.path.insert(0, str(assets / "groupmem-scoped-followup-20261208"))
    output.mkdir(parents=True, exist_ok=True)
    with (output / ".lock").open("a") as guard:
        fcntl.flock(guard, fcntl.LOCK_EX | fcntl.LOCK_NB)
        replay(assets, original, output, args.key_file, args.workers)


if __name__ == "__main__":
    main()
