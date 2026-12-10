"""Separate evidence changes from stochastic answers on the fixed GroupMemBench roster."""

import argparse
from collections import Counter, defaultdict
from decimal import Decimal
import fcntl
from pathlib import Path
from random import Random
from statistics import mean
import sys

from examples.groupmem import CORPORA, REVISION, questions
from examples.groupmem_answer_entailment import answer_key
from examples.groupmem_answer_provenance import (
    MODEL, PROVIDER, answer_prompt, judge_prompt, legacy_digest, load_run, pinned_prompts,
)
from examples.groupmem_evidence_routes_trial import read, sha, write
from quotemem_team.store import digest


EARLIER = "groupmem-minilm-full-20261210/full"
LATER = "groupmem-best-current-full-20261210"
RESERVED = "groupmem-candidate-choice-20261206/fresh/frozen-cohort.json"
ARMS = ("earlier_0", "later_0", "earlier_1", "later_1")
CAP = Decimal("12.50")
TOTAL = Decimal("850")
SEED = 2026121091
PER_CATEGORY = 8


def select(earlier, later, excluded):
    eligible = defaultdict(list)
    for key, row in sorted(later.items()):
        if key not in excluded and set(row["evidence"]) != set(earlier[key]["evidence"]):
            eligible[row["category"]].append(key)
    rng = Random(SEED)
    cases = [key for category in sorted(eligible) for key in rng.sample(eligible[category], PER_CATEGORY)]
    rng.shuffle(cases)
    assert len(cases) == len(set(cases)) == 48
    return cases


def repeat(case, prompts, parser, item, baseline, packets, call):
    """Pay for independent repetitions, including when candidate answer texts match."""
    offset = int(digest(case)[0], 16) % len(ARMS)
    result = {}
    for arm in ARMS[offset:] + ARMS[:offset]:
        packet = packets[arm]
        user = answer_prompt(item, packet["context"], paired=False)
        for suffix, thinking in (("", True), ("_retry", False)):
            reply, end = call(case, f"answer_{arm}{suffix}", prompts["agent"], user, thinking, 8192)
            _, answer = parser["split_reasoning_and_final"](reply)
            if answer and end != "length":
                break
        else:
            raise ValueError("Incomplete reader answer")
        user = judge_prompt(item, answer)
        for suffix in ("", "_retry"):
            reply, end = call(case, f"judge_{arm}{suffix}", prompts["judge"], user, False, 2048)
            grade = parser["parse_judgment"](reply)
            if grade is not None and end != "length":
                break
        else:
            raise ValueError("Incomplete judgment")
        result[arm] = {"correct": bool(grade), "answer": answer, "evidence_sha256": legacy_digest(packet["context"]),
                       "extra_tokens": 0, "new_sources": 0}
    return {"case": case, "category": baseline["category"], "baseline_correct": baseline["correct"], "arms": result}


def prepare(args, engine):
    prompts, parser = pinned_prompts(args.dataset_dir)
    earlier, later = (load_run(args.assets / name, prompts) for name in (EARLIER, LATER))
    assert earlier.rows.keys() == later.rows.keys()
    parent = args.assets / LATER
    ledger = read(parent / "audit.json")
    selection = read(parent / "selected-policy.json")
    reserved = args.assets / RESERVED
    excluded = set(read(reserved)["cases"]) | set(selection["pilot_cases"])
    selected = select(earlier.rows, later.rows, excluded)
    items = {f"{domain.lower()}/{case.case_id}": case for domain in CORPORA
             for case in questions(args.dataset_dir, domain, 0)}
    tasks, packets = {}, {}
    for key in selected:
        tasks[key] = items[key]
        first, second = earlier.rows[key], later.rows[key]
        assert first["category"] == second["category"]
        for row in (first, second):
            assert legacy_digest(row["evidence"]) == row["evidence_sha256"]
        packets[key] = {arm: {"context": (first if arm.startswith("earlier") else second)["evidence"]}
                        for arm in ARMS}
    assert tasks.keys() == packets.keys() == set(selected)

    assert ledger["completed"] == ledger["expected"] == 715
    assert sha(parent / "cost.jsonl") == ledger["file_hashes"]["cost.jsonl"]
    spent = Decimal(ledger["cumulative_upper_cny"])
    assert spent + CAP <= TOTAL
    provider_path = args.assets / PROVIDER
    assert sha(provider_path) == earlier.proof["provider"] == later.proof["provider"]
    provider = engine.load("context_repeat_provider", provider_path)
    assert provider.MODEL == MODEL
    provider.CAP, provider.peak = int(CAP * engine.UNITS), lambda now: True
    engine.OUT, engine.ARM, engine.CAP, engine.TOTAL = args.output, ARMS, CAP, TOTAL
    engine.evaluate = repeat
    protocol = {
        "cases": selected, "arms": ARMS, "seed": SEED, "dataset": REVISION, "model": MODEL,
        "selection": "Eight per category with changed passage sets; reserve and previous pilot excluded.",
        "primary": "Paired earlier-versus-later correctness, averaged over two independently judged answers.",
        "secondary": "Within-context and between-context disagreement, plus agreement with earlier verdicts.",
        "prompts_sha256": legacy_digest(prompts), "packets": digest(packets),
        "earlier": earlier.proof, "later": later.proof, "prior_ledger": sha(parent / "audit.json"),
        "excluded": [sha(reserved), sha(parent / "selected-policy.json")],
        "prior_cny": str(spent), "run_cap_cny": str(CAP), "project_cap_cny": str(TOTAL),
        "file_hashes": {"provider": sha(provider_path), "engine": sha(Path(engine.__file__)),
                        "wrapper": sha(Path(__file__))},
    }
    write(args.output / "protocol.json", protocol)
    return provider, prompts, parser, tasks, earlier.rows, packets, protocol


def sign_flip(differences):
    """Exact null by independently exchanging the context names for each question."""
    mass = Counter({0: 1})
    for difference in differences:
        previous, mass = mass, Counter()
        for score, weight in previous.items():
            mass[score + difference] += weight
            mass[score - difference] += weight
    total = abs(sum(differences))
    return sum(n for score, n in mass.items() if abs(score) >= total) / 2 ** len(differences)


def compare(args, engine):
    ledger, protocol = read(args.output / "audit.json"), read(args.output / "protocol.json")
    assert ledger["complete"] == ledger["expected"] == len(protocol["cases"]) == 48
    assert ledger["response_replay"] == ledger["saved_receipts"]
    for filename, fingerprint in ledger["sha256"].items():
        assert fingerprint == sha(args.output / filename)
    data = engine.load_stream(args.output / "pairs.jsonl")
    assert len(data) == len({row["case"] for row in data}) == len(protocol["cases"])
    originals = {side: {row["case"]: row["correct"] for row in engine.load_stream(args.assets / location / "pairs.jsonl")}
                 for side, location in (("earlier", EARLIER), ("later", LATER))}
    groups, cases = defaultdict(Counter), {}
    for row in data:
        key = row["case"]
        arms = row["arms"]
        previous = {side: originals[side][key] for side in originals}
        outcomes = {side: [arms[f"{side}_{n}"]["correct"] for n in range(2)] for side in originals}
        earlier, later = outcomes["earlier"], outcomes["later"]
        differences = sum(later) - sum(earlier)
        within = sum(values[0] != values[1] for values in outcomes.values())
        across = sum(first != second for first in earlier for second in later)
        cases[key] = {"category": row["category"], "archived": previous, "correct": outcomes,
                      "later_minus_earlier": differences, "within": within, "across": across}
        for name in ("all", row["category"]):
            groups[name].update(cases=1, earlier_correct=sum(earlier), later_correct=sum(later),
                                within_pairs=2, within_disagreements=within,
                                across_pairs=4, across_disagreements=across,
                                archived_earlier=previous["earlier"], archived_later=previous["later"])
            for side in originals:
                first, second = (arms[f"{side}_{i}"] for i in range(2))
                groups[name]["same_answer"] += answer_key(first["answer"]) == answer_key(second["answer"])
                groups[name]["same_answer_changed_verdict"] += (
                    answer_key(first["answer"]) == answer_key(second["answer"]) and first["correct"] != second["correct"]
                )
    result = {}
    for name, counts in groups.items():
        subset = [row for row in cases.values() if name in ("all", row["category"])]
        delta = [row["later_minus_earlier"] for row in subset]
        rng = Random(SEED)
        distribution = sorted(mean(rng.choices(delta, k=len(delta))) / 2 for _ in range(10000))
        result[name] = {**counts, "later_minus_earlier": mean(delta) / 2, "paired_randomization_p": sign_flip(delta),
                        "case_bootstrap_95": [distribution[250], distribution[9749]]}
    write(args.output / "repeatability.json", {"groups": result, "cases": cases, "audit": sha(args.output / "audit.json")})
    print(result["all"], flush=True)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("mode", choices=("preflight", "live", "audit"))
    for name in ("assets", "dataset-dir", "output"):
        cli.add_argument(f"--{name}", type=Path, required=True)
    cli.add_argument("--key-file", type=Path)
    cli.add_argument("--workers", type=int, choices=range(1, 9), default=6)
    args = cli.parse_args()
    if args.mode == "live" and args.key_file is None:
        cli.error("live mode requires --key-file")
    sys.path.insert(0, str(args.assets.resolve() / "groupmem-scoped-followup-20261208"))
    import paired as engine

    args.output.mkdir(parents=True, exist_ok=True)
    with (args.output / ".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        prepared = prepare(args, engine)
        count = len(prepared[-1]["cases"])
        if args.mode == "preflight":
            print(f"Sealed {count} questions and {count * len(ARMS)} independent reads, upper cost CNY {CAP}.", flush=True)
            return 0
        if args.mode == "live" and not engine.live(prepared, args.key_file, args.workers, count):
            return 2
        if not engine.audit(prepared):
            return 1
        compare(args, engine)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
