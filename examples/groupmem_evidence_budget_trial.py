"""Replay exact-clause packing at fixed candidate depth and reader cost."""

import argparse
from collections import Counter, defaultdict
from decimal import Decimal
import fcntl
import json
from pathlib import Path
from random import Random
import sys

from examples.groupmem import CORPORA
from examples.groupmem_claim_review import ReviewSources
from examples.groupmem_depth_selection import READER_EXPANSION
from examples.groupmem_depth_selection_trial import baseline_from, depth_sources
from examples.groupmem_evidence_budget import EvidenceBudget, MAX_SOURCES
from examples.groupmem_phrase_paths_trial import freeze, read, sha, tasks_for, transcript
from examples.groupmem_relation_index_trial import checked_excerpt, counter
from quotemem_team.store import digest


ARMS = ("relevance", "coverage")
PAID_ARMS = ("ordinary", "coverage")
PAID_SAMPLE = {"multi_hop": 7, "knowledge_update": 7, "abstention": 4,
               "temporal": 4, "user_implicit": 3, "term_ambiguity": 3}
PAID_LIMIT = Decimal("5")
PROJECT_LIMIT = Decimal("650")
SEED = 12109173


def protocol_for(assets, baseline):
    sources = depth_sources(assets)
    recent = assets / "groupmem-depth-selection-20261210/roster.json"
    pilot = assets / "groupmem-local-evidence-20261210/answer/paired/protocol.json"
    reserved = assets / "groupmem-candidate-choice-20261206/fresh/frozen-cohort.json"
    exclusions = set().union(*(read(path)["cases"] for path in (recent, pilot, reserved)))
    eligible = set().union(*(read(path).keys() for path in sources.values()))
    groups = defaultdict(list)
    for case in sorted(eligible - exclusions):
        groups[baseline[case]["category"]].append(case)
    rng = Random(SEED)
    roster = [case for group, n in PAID_SAMPLE.items() for case in rng.sample(groups[group], n)]
    rng.shuffle(roster)
    return {
        "source_files": {str(file): sha(file) for file in (*sources.values(), recent, pilot, reserved,
                        Path(__file__), Path("examples/groupmem_evidence_budget.py"))},
        "baseline_sha256": read(assets / "groupmem-minilm-full-20261210/full/audit.json")["file_hashes"]["pairs.jsonl"],
        "retrieval_inputs": "question, asker, displayed evidence, canonical original sources and contextual hybrid IDs",
        "cutoff": 240, "extra_tokens": READER_EXPANSION, "source_limit": MAX_SOURCES,
        "offline_roster": sorted(eligible), "paid_roster": roster, "excluded_from_paid": sorted(exclusions),
        "criterion": "five previous misses with new packed reference phrases and two net gains over relevance packing",
    }


def prepare(assets, output, baseline, protocol):
    count = counter(assets)
    trace = {}
    for domain, source in depth_sources(assets).items():
        index = transcript(domain)
        resolver = ReviewSources(index)
        tasks = {case: (item["question"], item["asking_user_id"]) for case, (_, item) in tasks_for(domain).items()}
        rankings = read(source)
        packets = {}
        for case, rankings_for_case in rankings.items():
            question, asker = tasks[case]
            row = baseline[case]
            prefix = row["evidence"]
            parts = resolver.packets(prefix)
            known = {part["node"] for part in parts} | set(row["opened"]) | set(row["supplement"])
            nodes = rankings_for_case["contextual_hybrid"]
            assert len(nodes) == len(set(nodes)) == protocol["cutoff"]
            available = [node for node in nodes if node not in known]
            chooser = EvidenceBudget(index, question, asker, [part["body"] for part in parts], count)
            options = chooser.options(available)
            packed = {}
            for mode in ARMS:
                pack = chooser.pack(prefix, options, READER_EXPANSION, balanced=mode == "coverage")
                assert pack["context"][:len(prefix)] == prefix
                packed[mode] = {"extras": pack["context"][len(prefix):], "ids": pack["new_nodes"],
                                "tokens": pack["extra_tokens"]}
            packets[case] = packed
        path = output / f"{domain.lower()}-packets.json"
        freeze(path, packets)
        trace[path.name] = sha(path)
        print(f"Sealed {len(packets)} {domain} reader packets.", flush=True)
    freeze(output / "packets.json", trace)


def load_packets(output):
    table = {}
    for name, fingerprint in read(output / "packets.json").items():
        path = output / name
        assert sha(path) == fingerprint
        table.update(read(path))
    return table


def audit(assets, output, baseline, protocol):
    from measure import contains, literal_evidence, pair_metrics

    count = counter(assets)
    packets = load_packets(output)
    assert packets.keys() == set(protocol["offline_roster"])
    groups = defaultdict(Counter)
    comparisons = defaultdict(list)
    for domain in sorted(CORPORA):
        index = transcript(domain)
        resolver = ReviewSources(index)
        tasks = tasks_for(domain)
        candidates = packets.keys() & tasks.keys()
        clues = literal_evidence(index, candidates, tasks)
        rankings = read(depth_sources(assets)[domain])
        for case in sorted(candidates):
            base = baseline[case]
            prefix = base["evidence"]
            before = count(prefix)
            shown = {part["node"] for part in resolver.packets(prefix)} | set(base["opened"]) | set(base["supplement"])
            witnesses = clues[case]
            possible = bool(witnesses) and not contains(prefix, witnesses)
            populations = ["all", base["category"]]
            if case not in protocol["excluded_from_paid"]:
                populations.append("untuned")
            if not base["correct"]:
                populations.extend(group + "_miss" for group in tuple(populations))
            flags = {}
            for arm, packet in packets[case].items():
                assert packet["ids"] == [checked_excerpt(text, index)[0].node for text in packet["extras"]]
                assert len(set(packet["ids"])) == len(packet["ids"]) <= MAX_SOURCES
                assert set(packet["ids"]) <= set(rankings[case]["contextual_hybrid"])
                assert set(packet["ids"]).isdisjoint(shown)
                size = count([*prefix, *packet["extras"]]) - before
                assert size == packet["tokens"] and 0 <= size <= READER_EXPANSION
                flags[arm] = possible and contains(packet["extras"], witnesses)
            for group in populations:
                stats = groups[group]
                stats["n"] += 1
                stats["has_unseen_witness"] += possible
                for arm in ARMS:
                    stats[arm + "_tokens"] += packets[case][arm]["tokens"]
                    stats[arm + "_packed"] += flags[arm]
                    stats[arm + "_sources"] += len(packets[case][arm]["ids"])
                if possible:
                    comparisons[group].append(tuple(flags[arm] for arm in ARMS))
    result = {group: {**records, "paired": pair_metrics(comparisons[group])}
              for group, records in groups.items()}
    freeze(output / "audit.json", result)
    print(json.dumps({group: result[group] for group in ("all", "all_miss", "untuned_miss",
                                                        "multi_hop_miss", "knowledge_update_miss")}, indent=2))


def paid(assets, output, baseline, protocol, keyfile, workers):
    import paired as engine

    report = read(output / "audit.json")
    misses = report["untuned_miss"]
    if misses["coverage_packed"] < 5 or misses["paired"]["new"] - misses["paired"]["lost"] < 2:
        raise ValueError("Offline packed evidence did not pass the recorded threshold for the paid trial")
    ledger = assets / "groupmem-depth-selection-20261210/paired/audit.json"
    prior = Decimal(read(ledger)["cumulative_upper_cny"])
    assert prior + PAID_LIMIT <= PROJECT_LIMIT
    prepared = load_packets(output)
    roster = protocol["paid_roster"]
    tasks = {}
    for domain in CORPORA:
        tasks.update({case: item for case, (_, item) in tasks_for(domain).items() if case in roster})
    packets = {}
    for case in roster:
        row = baseline[case]
        packed = prepared[case]["coverage"]
        packets[case] = {
            "ordinary": {"context": row["evidence"], "new_nodes": [], "extra_tokens": 0},
            "coverage": {"context": [*row["evidence"], *packed["extras"]],
                         "new_nodes": packed["ids"], "extra_tokens": packed["tokens"]},
        }
    assert tasks.keys() == packets.keys()
    provider = engine.load("budget_coverage_provider", assets / "groupmem-v4-flash-0731-20261203/run.py")
    provider.CAP = int(PAID_LIMIT * engine.UNITS)
    provider.peak = lambda now: True
    grader = engine.load("budget_coverage_grader", assets / "groupmem-update-trails-20261204/paid.py")
    prompts, parser = grader.prompts_and_parser()
    original = engine.load("budget_coverage_original", assets / "groupmem-preview-full-812b83c-20261205/run.py")
    assert original.digest(prompts) == read(assets / "groupmem-minilm-full-20261210/full/protocol.json")["prompts_sha256"]
    assert provider.MODEL == "deepseek-v4-flash-0731"
    engine.OUT, engine.ARM, engine.CAP, engine.TOTAL = output / "paired", PAID_ARMS, PAID_LIMIT, PROJECT_LIMIT
    engine.OUT.mkdir(exist_ok=True)
    live = {**protocol, "cases": roster, "model": provider.MODEL, "prior_cny": str(prior),
            "cap_cny": str(PAID_LIMIT), "ledger_sha256": sha(ledger), "packets_sha256": digest(packets),
            "offline_audit_sha256": sha(output / "audit.json")}
    engine.freeze(engine.OUT / "protocol.json", live)
    frames = provider, prompts, parser, tasks, baseline, packets, live
    if keyfile is not None and not engine.live(frames, keyfile, workers, len(roster)):
        return 2
    assert engine.audit(frames)
    return 0


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("stage", choices=("prepare", "audit", "live", "audit-paid"))
    cli.add_argument("--assets", type=Path, required=True)
    cli.add_argument("--output", type=Path, required=True)
    cli.add_argument("--key-file", type=Path)
    cli.add_argument("--workers", type=int, default=12, choices=range(1, 25))
    args = cli.parse_args()
    if args.stage == "live" and not args.key_file:
        cli.error("live mode requires a key file")
    assets, output = args.assets.resolve(), args.output.resolve()
    sys.path.insert(0, str(assets / "groupmem-selection-fusion-20261208"))
    sys.path.insert(0, str(assets / "groupmem-scoped-followup-20261208"))
    output.mkdir(parents=True, exist_ok=True)
    baseline = baseline_from(assets)
    with (output / ".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        protocol = protocol_for(assets, baseline)
        freeze(output / "protocol.json", protocol)
        if args.stage == "prepare":
            prepare(assets, output, baseline, protocol)
        elif args.stage == "audit":
            audit(assets, output, baseline, protocol)
        else:
            return paid(assets, output, baseline, protocol,
                        args.key_file if args.stage == "live" else None, args.workers)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
