"""Test scoped decision-pair labels on fixed evidence with fresh DeepSeek answers."""

import argparse
from collections import Counter, defaultdict
from dataclasses import asdict
from decimal import Decimal
import fcntl
from functools import partial
from pathlib import Path
from random import Random
import sys

from examples.groupmem import CORPORA
from examples.groupmem_decision_contrast import DecisionContrast, SYSTEM, render_contrasts
from examples.groupmem_evidence_routes_trial import base, domain_config, read, sha, write
from examples.groupmem_reader_coverage_trial import fast_tokenizer
from quotemem_team.store import digest


ARMS = ("ordinary", "verbatim_pair", "version_pair")
SEED = 2026121043
TARGETS = {"knowledge_update": 8, "multi_hop": 2, "abstention": 2}
CAP = Decimal("10.00")
TOTAL = Decimal("750")
PRIOR = "groupmem-reader-depth-holdout-20261210/paired/audit.json"
EXCLUDED = (
    "groupmem-reader-depth-holdout-20261210/roster.json",
    "groupmem-reader-sparse-20261210/minilm-diagnostic.json",
    "groupmem-candidate-choice-20261206/fresh/frozen-cohort.json",
)


def draw(assets, rows):
    excluded = {case for path in EXCLUDED for case in read(assets / path)["cases"]}
    groups = defaultdict(list)
    for case in sorted(rows.keys() - excluded):
        domain, case_id = case.split("/")
        groups[domain, case_id.rsplit("_", 1)[0]].append(case)
    generator = Random(SEED)
    cases = [case for domain in sorted(CORPORA) for kind, size in TARGETS.items()
             for case in generator.sample(groups[domain.lower(), kind], size)]
    generator.shuffle(cases)
    assert len(set(cases)) == len(cases) == len(CORPORA) * sum(TARGETS.values())
    return cases


def prepared(args, engine):
    rows, original = base(args.assets)
    roster = draw(args.assets, rows)
    tasks, packets, resolvers, candidate_counts = {}, {}, {}, Counter()
    for domain in CORPORA:
        archive, questions = domain_config(args.dataset_dir, domain)
        bank = resolvers[domain.lower()] = DecisionContrast(archive)
        for case in sorted(questions.keys() & set(roster)):
            question = questions[case]
            query = question.query.partition(": ")[2]
            tasks[case] = {"question": query, "asking_user_id": question.asker, "answer": question.answer}
            context = rows[case]["evidence"]
            inventory = bank.inventory(query, context)
            eligible = bank.has_candidate(inventory)
            packets[case] = {"context": context, "inventory": inventory, "eligible": eligible}
            candidate_counts[case.rsplit("/", 1)[1].rsplit("_", 1)[0]] += eligible
    assert tasks.keys() == packets.keys() == set(roster)
    ledger = args.assets / PRIOR
    prior = Decimal(read(ledger)["cumulative_upper_cny"])
    assert prior + CAP <= TOTAL
    provider_path = args.assets / "groupmem-v4-flash-0731-20261203/run.py"
    grader_path = args.assets / "groupmem-update-trails-20261204/paid.py"
    provider = engine.load("decision_contrast_provider", provider_path)
    provider.CAP, provider.peak = int(CAP * engine.UNITS), lambda now: True
    prompts, parser = engine.load("decision_contrast_grader", grader_path).prompts_and_parser()
    check = engine.load("decision_contrast_hash", args.assets / "groupmem-preview-full-812b83c-20261205/run.py")
    previous = read(args.assets / "groupmem-minilm-full-20261210/full/protocol.json")
    assert provider.MODEL == previous["model"] and check.digest(prompts) == previous["prompts_sha256"]
    state = {
        "cases": roster, "seed": SEED, "sample_per_domain": TARGETS, "arms": ARMS, "model": provider.MODEL,
        "prior_cny": str(prior), "cap_cny": str(CAP), "project_cap_cny": str(TOTAL),
        "baseline_sha256": sha(original), "ledger_sha256": sha(ledger), "prompts_sha256": check.digest(prompts),
        "artifacts": {str(path): sha(path) for path in (Path(__file__), Path("examples/groupmem_decision_contrast.py"),
                                                       provider_path, grader_path)},
        "exclusions": {name: sha(args.assets / name) for name in EXCLUDED},
        "candidate_counts": dict(candidate_counts),
        "inventory_sha256": digest({case: {ref: [item.message.node, item.start, item.end]
                                           for ref, item in row["inventory"].items()}
                                    for case, row in packets.items()}),
        "complete_context_sha256": digest({case: row["context"] for case, row in packets.items()}),
        "rule": "append verified original pairs to intact frozen context; label only one of two otherwise matched arms",
        "sampling": "fixed by domain and question type before reading evidence or verdicts",
    }
    engine.OUT, engine.ARM, engine.CAP, engine.TOTAL = args.output / "paired", ARMS, CAP, TOTAL
    engine.OUT.mkdir(exist_ok=True)
    write(engine.OUT / "protocol.json", state)
    print(f"Prepared {len(roster)} cases; structural candidates on {sum(candidate_counts.values())}.", flush=True)
    return (provider, prompts, parser, tasks, rows, packets, state), resolvers


def evaluate(standard, resolvers, measure, case, prompts, parser, item, baseline, packet, call):
    context, inventory = packet["context"], packet["inventory"]
    resolver = resolvers[case.split("/")[0]]
    contrasts = ()
    if packet["eligible"]:
        body = resolver.request(item["question"], item["asking_user_id"], inventory)
        raw, end = call(case, "match_decision_pair", SYSTEM, body, False, 700)
        if end != "length":
            contrasts = resolver.validate(raw, inventory)
    ordinary = {"context": context, "new_nodes": [], "extra_tokens": 0}
    evidence = {arm: ordinary for arm in ARMS}
    if contrasts:
        nodes = sorted({inventory[ref].message.node for pair in contrasts for ref in (pair.earlier, pair.later)})
        before = measure(context)
        for label, arm in ((False, "verbatim_pair"), (True, "version_pair")):
            prompt_context = [*context, render_contrasts(inventory, contrasts, labeled=label)]
            evidence[arm] = {"context": prompt_context, "new_nodes": nodes,
                             "extra_tokens": measure(prompt_context) - before}
    result = standard(case, prompts, parser, item, baseline, evidence, call)
    result["contrasts"] = [{"earlier": inventory[entry.earlier].message.node,
                            "later": inventory[entry.later].message.node,
                            "earlier_span": [inventory[entry.earlier].start, inventory[entry.earlier].end],
                            "later_span": [inventory[entry.later].start, inventory[entry.later].end],
                            **{key: value for key, value in asdict(entry).items() if key in ("subject", "status")}}
                           for entry in contrasts]
    return result


def report(args, engine):
    from measure import pair_metrics

    groups = defaultdict(list)
    rows = engine.load_stream(engine.OUT / "pairs.jsonl")
    for row in rows:
        groups["all"].append(row)
        groups[row["category"]].append(row)
        if row["contrasts"]:
            groups["activated"].append(row)
    result = {}
    for key, group in groups.items():
        flags = {arm: [row["arms"][arm]["correct"] for row in group] for arm in ARMS}
        result[key] = {"n": len(group), "scores": {arm: sum(flags[arm]) for arm in ARMS},
                       "labels_vs_verbatim": pair_metrics(list(zip(flags["verbatim_pair"], flags["version_pair"]))),
                       "labels_vs_ordinary": pair_metrics(list(zip(flags["ordinary"], flags["version_pair"]))),
                       "verbatim_vs_ordinary": pair_metrics(list(zip(flags["ordinary"], flags["verbatim_pair"]))),
                       "valid_pairs": sum(len(row["contrasts"]) for row in group)}
    report_file = args.output / "comparisons.json"
    write(report_file, result)
    print(result.get("all"), flush=True)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("mode", choices=("preflight", "live", "audit"))
    for name in ("assets", "dataset-dir", "output"):
        cli.add_argument(f"--{name}", type=Path, required=True)
    cli.add_argument("--workers", type=int, choices=range(1, 17), default=10)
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
        frame, resolvers = prepared(args, engine)
        engine.evaluate = partial(evaluate, engine.evaluate, resolvers, fast_tokenizer(args.assets))
        if args.mode == "preflight":
            return 0
        if args.mode == "live" and not engine.live(frame, args.key_file, args.workers, len(frame[-1]["cases"])):
            return 2
        if not engine.audit(frame):
            return 1
        audit = read(engine.OUT / "audit.json")
        assert audit["response_replay"] == audit["saved_receipts"]
        report(args, engine)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
