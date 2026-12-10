"""Evaluate question-only source discovery without compressing the reader context."""

import argparse
from collections import Counter, defaultdict
from decimal import Decimal
import fcntl
from functools import partial
from pathlib import Path
from random import Random
from statistics import mean
import sys

from examples.groupmem import CORPORA, questions
from examples.groupmem_bge_segments import render_selection
from examples.groupmem_claim_review import ReviewSources
from examples.groupmem_evidence_routes_trial import base, domain_config, read, sha, write
from examples.groupmem_missing_update_probe import APPEND_TOKENS, RANKS, source_packet
from examples.groupmem_reader_coverage_trial import fast_tokenizer
from examples.groupmem_updates import update_query
from examples.groupmem_witness_ablation import SELECTOR, select
from quotemem_team.store import digest


ARMS = ("ordinary", "independent_partial")
PRIOR = "groupmem-unanchored-selection-20261210/paired/audit.json"
EXCLUSIONS = (
    "groupmem-missing-update-probe-20261210/paired/protocol.json",
    "groupmem-candidate-choice-20261206/fresh/frozen-cohort.json",
)
CAP = Decimal("8.50")
TOTAL = Decimal("750")
SEED = 2026121057
PER_DOMAIN = {"knowledge_update": 8, "other": 4}
SYSTEM = SELECTOR + (
    " The displayed candidates are from a new search. Answer the selection task from these originals alone. "
    "Return complete only if they support every required fact. Return partial when they establish a "
    "specific useful part of the requested decision. Do not include background-only messages."
)


def draw(dataset, assets):
    excluded = {case for path in EXCLUSIONS for case in read(assets / path)["cases"]}
    groups = defaultdict(list)
    for domain in sorted(CORPORA):
        for item in questions(dataset, domain, 0):
            case = f"{domain.lower()}/{item.case_id}"
            if case not in excluded and update_query(item.query.partition(": ")[2]):
                kind = item.category if item.category == "knowledge_update" else "other"
                groups[domain, kind].append(case)
    generator = Random(SEED)
    sample = [case for domain in sorted(CORPORA) for kind, n in PER_DOMAIN.items()
              for case in generator.sample(sorted(groups[domain, kind]), n)]
    generator.shuffle(sample)
    assert len(sample) == len(set(sample)) == 48
    return sample


def prepare(args, engine):
    archived, baseline_file = base(args.assets)
    roster = draw(args.dataset_dir, args.assets)
    measure = fast_tokenizer(args.assets)
    tasks, inputs, pins = {}, {}, {}
    sizes = []
    for domain in CORPORA:
        archive, records = domain_config(args.dataset_dir, domain)
        resolver = ReviewSources(archive)
        folder = args.assets / RANKS / domain.lower()
        pin = read(folder / "ranks-audit.json")
        assert sha(folder / "ranks.json") == pin["ranks_sha256"]
        pins[domain] = pin["ranks_sha256"]
        orders = read(folder / "ranks.json")
        for case in sorted(records.keys() & set(roster)):
            item = records[case]
            query = item.query.partition(": ")[2]
            tasks[case] = {"question": query, "asking_user_id": item.asker, "answer": item.answer}
            row = archived[case]
            prefix = row["evidence"]
            assert measure(prefix) == row["reader_tokens"]
            matched = {record["node"] for record in resolver.packets(prefix)} | set(row["opened"])
            assert not set(orders[case]["complete"]) & matched
            bank, tokens = source_packet(archive, orders[case]["complete"], measure)
            sizes.append(tokens)
            inputs[case] = {"context": prefix, "bank": bank}
            assert all(item["text"] == render_selection(archive, item["node"])[0] for item in bank.values())
    assert tasks.keys() == inputs.keys() == set(roster)
    ledger = args.assets / PRIOR
    old = read(ledger)
    assert old["complete"] == 30 and old["response_replay"] == old["saved_receipts"]
    prior = Decimal(old["cumulative_upper_cny"])
    assert prior + CAP <= TOTAL
    provider_path = args.assets / "groupmem-v4-flash-0731-20261203/run.py"
    grader_path = args.assets / "groupmem-update-trails-20261204/paid.py"
    provider = engine.load("independent_bank_provider", provider_path)
    provider.CAP, provider.peak = int(CAP * engine.UNITS), lambda now: True
    prompts, parser = engine.load("independent_bank_grader", grader_path).prompts_and_parser()
    hasher = engine.load("independent_bank_hash", args.assets / "groupmem-preview-full-812b83c-20261205/run.py")
    previous = read(args.assets / "groupmem-minilm-full-20261210/full/protocol.json")
    assert provider.MODEL == previous["model"] and hasher.digest(prompts) == previous["prompts_sha256"]
    engine.OUT, engine.ARM, engine.CAP, engine.TOTAL = args.output / "paired", ARMS, CAP, TOTAL
    engine.OUT.mkdir(exist_ok=True)
    protocol = {
        "cases": roster, "arms": ARMS, "seed": SEED, "model": provider.MODEL,
        "prior_cny": str(prior), "run_cap_cny": str(CAP), "project_cap_cny": str(TOTAL),
        "sample": PER_DOMAIN, "rank_sha256": pins, "input_sha256": digest(inputs),
        "baseline_sha256": sha(baseline_file), "prior_ledger_sha256": sha(ledger),
        "prompts_sha256": previous["prompts_sha256"],
        "files_sha256": {str(path): sha(path) for path in (Path(__file__), provider_path, grader_path)},
        "exclusions": {name: sha(args.assets / name) for name in EXCLUSIONS},
        "gate": "question-only update_query; type used for stratification, never supplied to the selector",
        "mode": "selector sees only new dense candidates; complete or partial originals appended to intact evidence",
        "mean_bank_tokens": round(mean(sizes), 1),
    }
    write(engine.OUT / "protocol.json", protocol)
    print(f"Sealed {len(roster)} independent cases. Mean bank tokens {protocol['mean_bank_tokens']}.", flush=True)
    return provider, prompts, parser, tasks, archived, inputs, protocol


def evaluate(standard, meter, case, prompts, parser, item, baseline, packet, call):
    prefix, bank = packet["context"], packet["bank"]
    question = f"Asking user: {item['asking_user_id']}\nQuestion: {item['question']}"
    inventory = "\n\n".join(f"{key} {row['text']}" for key, row in bank.items())
    raw, stop = call(case, "select_independent", SYSTEM,
                     question + "\n\nNew candidate originals:\n" + inventory, False, 640)
    status, keys = select(raw, bank) if stop != "length" else ("truncated", ())
    passages, nodes = list(prefix), []
    before = meter(prefix)
    if status in ("complete", "partial"):
        for key in keys:
            candidate = bank[key]
            if meter([*passages, candidate["text"]]) - before <= APPEND_TOKENS:
                passages.append(candidate["text"])
                nodes.append(candidate["node"])
    ordinary = {"context": prefix, "new_nodes": [], "extra_tokens": 0}
    appended = {"context": passages, "new_nodes": nodes, "extra_tokens": meter(passages) - before}
    result = standard(case, prompts, parser, item, baseline,
                      {"ordinary": ordinary, "independent_partial": appended}, call)
    result["selection"] = {"status": status, "appended": nodes}
    return result


def report(engine, args):
    from measure import pair_metrics

    groups = defaultdict(list)
    for row in engine.load_stream(engine.OUT / "pairs.jsonl"):
        key = "knowledge_update" if row["category"] == "knowledge_update" else "other"
        for group in ("all", key, row["case"].split("/")[0]):
            groups[group].append(row)
    result = {key: {
        "n": len(rows), "scores": {arm: sum(row["arms"][arm]["correct"] for row in rows) for arm in ARMS},
        "status": dict(Counter(row["selection"]["status"] for row in rows)),
        "active": sum(bool(row["selection"]["appended"]) for row in rows),
        "vs_ordinary": pair_metrics([(row["arms"]["ordinary"]["correct"], row["arms"]["independent_partial"]["correct"])
                                     for row in rows]),
    } for key, rows in groups.items()}
    write(args.output / "comparisons.json", result)
    print(result["all"], flush=True)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("mode", choices=("preflight", "live", "audit"))
    for name in ("assets", "dataset-dir", "output"):
        cli.add_argument(f"--{name}", type=Path, required=True)
    cli.add_argument("--workers", type=int, choices=range(1, 13), default=8)
    cli.add_argument("--key-file", type=Path)
    args = cli.parse_args()
    if args.mode == "live" and args.key_file is None:
        cli.error("live mode requires --key-file")
    args.output.mkdir(parents=True, exist_ok=True)
    for name in ("groupmem-selection-fusion-20261208", "groupmem-scoped-followup-20261208"):
        sys.path.insert(0, str(args.assets.resolve() / name))
    import paired as engine

    with (args.output / ".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        frame = prepare(args, engine)
        engine.evaluate = partial(evaluate, engine.evaluate, fast_tokenizer(args.assets))
        if args.mode == "preflight":
            return 0
        if args.mode == "live" and not engine.live(frame, args.key_file, args.workers, len(frame[-1]["cases"])):
            return 2
        if not engine.audit(frame):
            return 1
        audit = read(engine.OUT / "audit.json")
        assert audit["response_replay"] == audit["saved_receipts"]
        report(engine, args)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
