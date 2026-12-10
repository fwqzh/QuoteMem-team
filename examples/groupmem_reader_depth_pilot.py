"""Test deeper MiniLM selection against matched fresh DeepSeek readers."""

import argparse
from collections import defaultdict
from decimal import Decimal
import fcntl
import json
from math import isfinite
from pathlib import Path
from random import Random
import sys

from examples.groupmem import CORPORA
from examples.groupmem_bge_segments import READ_SOURCES, READ_TOKENS, reader_packet, render_selection
from examples.groupmem_claim_review import ReviewSources
from examples.groupmem_evidence_routes_trial import base, domain_config, read, sha, tokenizer, write
from examples.groupmem_reader_coverage_trial import WIDE, fast_tokenizer, minilm
from quotemem_team.store import digest


ARMS = ("depth_100", "depth_240", "ordinary")
CONTROL_DEPTH = 100
SEED = 2026121041
PER_DOMAIN = {"multi_hop": 4, "knowledge_update": 4, "temporal": 3, "term_ambiguity": 2,
              "abstention": 2, "user_implicit": 1}
CAP = Decimal("12.00")
TOTAL = Decimal("750")
EXCLUSIONS = (
    "groupmem-candidate-choice-20261206/fresh/frozen-cohort.json",
    "groupmem-window-reader-20261210/roster.json",
    "groupmem-joint-pairs-20261210-filtered/paired/protocol.json",
    "groupmem-depth-selection-20261210/roster.json",
    "groupmem-reader-sparse-20261210/minilm-diagnostic.json",
    "groupmem-scoped-followup-20261208/paired/protocol.json",
    "groupmem-local-evidence-20261210/answer/protocol.json",
)
PRIOR = "groupmem-joint-pairs-20261210-filtered/paired/audit.json"
RANKS = "groupmem-bge-segments-20261210"


def manifest(args, rows, baseline_file):
    exclusions = {name: sha(args.assets / name) for name in EXCLUSIONS}
    excluded = {case for name in EXCLUSIONS for case in read(args.assets / name)["cases"]}
    cells = defaultdict(list)
    for case in sorted(rows.keys() - excluded):
        domain, identifier = case.split("/")
        cells[domain, identifier.rsplit("_", 1)[0]].append(case)
    rng = Random(SEED)
    roster = [case for domain in sorted(CORPORA)
              for kind, size in sorted(PER_DOMAIN.items())
              for case in rng.sample(cells[domain.lower(), kind], size)]
    rng.shuffle(roster)
    assert len(set(roster)) == len(roster) == len(CORPORA) * sum(PER_DOMAIN.values())
    record = {
        "cases": roster, "seed": SEED, "per_domain": PER_DOMAIN, "exclusions": exclusions,
        "rank_inputs": {domain: sha(args.assets / RANKS / domain.lower() / "ranks-audit.json")
                        for domain in CORPORA},
        "baseline_sha256": sha(baseline_file), "runner_sha256": sha(Path(__file__)),
        "depths": [CONTROL_DEPTH, WIDE], "sources": READ_SOURCES, "added_tokens": READ_TOKENS,
        "primary": "depth_240 versus depth_100 with the same frozen starting context",
        "control": "reattempt the complete frozen reader context with no extra source",
        "sampling": "fixed by domain and question type; reference answers and verdicts are excluded from sampling",
    }
    write(args.output / "roster.json", record)
    return record


def domain_bank(args, domain, roster):
    folder = args.assets / RANKS / domain.lower()
    assert sha(folder / "ranks-audit.json") == roster["rank_inputs"][domain]
    pin = read(folder / "ranks-audit.json")
    assert sha(folder / "ranks.json") == pin["ranks_sha256"]
    return {case: row["complete"][:WIDE] for case, row in read(folder / "ranks.json").items()}


def seal(args, rows, roster):
    meter = fast_tokenizer(args.assets)
    ranker, pins = minilm(args.assets)
    write(args.output / "ranker.json", pins)
    for domain in CORPORA:
        archive, questions = domain_config(args.dataset_dir, domain)
        bank = domain_bank(args, domain, roster)
        resolver = ReviewSources(archive)
        archive_rows = archive.transcript.by_node
        domain_cases = sorted(questions.keys() & set(roster["cases"]))
        folder = args.output / domain.lower()
        folder.mkdir(exist_ok=True)
        for case in domain_cases:
            path = folder / f"{case.split('/')[1]}.json"
            if path.exists():
                continue
            prefix = rows[case]["evidence"]
            candidates = bank[case]
            visible = {entry["node"] for entry in resolver.packets(prefix)} | set(rows[case]["opened"])
            assert len(set(candidates)) == WIDE and not set(candidates) & visible
            query = questions[case].query.partition(": ")[2]
            by_size = sorted(candidates, key=lambda node: len(archive_rows[node].text))
            scores = dict(zip(by_size, ranker.score(query, [archive_rows[node].render() for node in by_size]),
                              strict=True))
            assert all(isfinite(value) for value in scores.values())
            arms = {}
            for name, depth in zip(ARMS[:2], (CONTROL_DEPTH, WIDE), strict=True):
                ordered = sorted(candidates[:depth], key=lambda node: -scores[node])
                context, selected, tokens = reader_packet(prefix, ordered, archive, meter)
                arms[name] = {"added": [item["node"] for item in selected], "extra_tokens": tokens,
                              "sha256": digest(context)}
            write(path, arms)
        print(f"Sealed {domain}: {len(domain_cases)}/{len(domain_cases)} paired contexts.", flush=True)
    write(args.output / "packet-hashes.json", {
        case: sha(args.output / f"{case}.json") for case in roster["cases"]
    })


def prepared(args, rows, roster):
    import paired as engine

    measure = tokenizer(args.assets)
    hashes = read(args.output / "packet-hashes.json")
    assert hashes.keys() == set(roster["cases"])
    tasks, evidence = {}, {}
    for domain in CORPORA:
        archive, questions = domain_config(args.dataset_dir, domain)
        banks = domain_bank(args, domain, roster)
        for case in sorted(questions.keys() & hashes.keys()):
            path = args.output / f"{case}.json"
            assert sha(path) == hashes[case]
            packets = read(path)
            assert set(packets) == set(ARMS[:2])
            question = questions[case]
            tasks[case] = {"question": question.query.partition(": ")[2],
                           "asking_user_id": question.asker, "answer": question.answer}
            prefix = rows[case]["evidence"]
            before = measure(prefix)
            assert before == rows[case]["reader_tokens"]
            pairs = {"ordinary": {"context": prefix, "new_nodes": [], "extra_tokens": 0}}
            for arm, depth in zip(ARMS[:2], (CONTROL_DEPTH, WIDE), strict=True):
                item = packets[arm]
                nodes = item["added"]
                assert len(set(nodes)) == len(nodes) <= READ_SOURCES
                assert set(nodes) <= set(banks[case][:depth])
                context = [*prefix, *(render_selection(archive, node)[0] for node in nodes)]
                assert digest(context) == item["sha256"]
                assert measure(context) - before == item["extra_tokens"] <= READ_TOKENS
                pairs[arm] = {"context": context, "new_nodes": nodes, "extra_tokens": item["extra_tokens"]}
            evidence[case] = pairs
    assert tasks.keys() == evidence.keys() == hashes.keys()
    ledger = args.assets / PRIOR
    prior = Decimal(read(ledger)["cumulative_upper_cny"])
    assert prior + CAP <= TOTAL
    provider = engine.load("reader_depth_provider", args.assets / "groupmem-v4-flash-0731-20261203/run.py")
    provider.CAP, provider.peak = int(CAP * engine.UNITS), lambda now: True
    grader = engine.load("reader_depth_grader", args.assets / "groupmem-update-trails-20261204/paid.py")
    prompts, parser = grader.prompts_and_parser()
    previous = read(args.assets / "groupmem-minilm-full-20261210/full/protocol.json")
    hasher = engine.load("reader_depth_prompt_hash", args.assets / "groupmem-preview-full-812b83c-20261205/run.py")
    assert provider.MODEL == previous["model"] and hasher.digest(prompts) == previous["prompts_sha256"]
    engine.OUT, engine.ARM, engine.CAP, engine.TOTAL = args.output / "paired", ARMS, CAP, TOTAL
    engine.OUT.mkdir(exist_ok=True)
    protocol = {
        "cases": roster["cases"], "model": provider.MODEL, "arms": ARMS, "prior_cny": str(prior),
        "run_cap_cny": str(CAP), "project_cap_cny": str(TOTAL), "primary": roster["primary"],
        "prompts_sha256": previous["prompts_sha256"], "evidence_sha256": digest(evidence),
        "answer_token_limit": 8192, "retry_empty_answer": True,
        "roster_sha256": sha(args.output / "roster.json"), "ledger_sha256": sha(ledger),
        "ranker_sha256": sha(args.output / "ranker.json"),
    }
    write(engine.OUT / "protocol.json", protocol)
    return engine, (provider, prompts, parser, tasks, rows, evidence, protocol)


def comparisons(engine, frame, args):
    from measure import pair_metrics

    groups = defaultdict(list)
    for line in (engine.OUT / "pairs.jsonl").read_text().splitlines():
        row = json.loads(line)
        flags = {arm: part["correct"] for arm, part in row["arms"].items()}
        for group in ("all", row["category"], row["case"].split("/")[0]):
            groups[group].append(flags)
    result = {group: {"n": len(rows), "scores": {arm: sum(row[arm] for row in rows) for arm in ARMS},
                      "wide_vs_narrow": pair_metrics([(row["depth_100"], row["depth_240"]) for row in rows]),
                      "wide_vs_ordinary": pair_metrics([(row["ordinary"], row["depth_240"]) for row in rows])}
              for group, rows in groups.items()}
    roster = read(args.output / "roster.json")
    banks = {case: candidates for domain in CORPORA for case, candidates in domain_bank(args, domain, roster).items()
             if case in frame[5]}
    result["evidence_comparison"] = {
        "distinct_depths": sum(p["depth_100"]["context"] != p["depth_240"]["context"] for p in frame[5].values()),
        "used_source_beyond_100": sum(not set(p["depth_240"]["new_nodes"]) <= set(banks[case][:CONTROL_DEPTH])
                                      for case, p in frame[5].items()),
    }
    write(args.output / "comparisons.json", result)
    print(result["all"], flush=True)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("mode", choices=("seal", "preflight", "live", "audit"))
    for name in ("assets", "dataset-dir", "output"):
        cli.add_argument(f"--{name}", type=Path, required=True)
    cli.add_argument("--key-file", type=Path)
    cli.add_argument("--workers", type=int, choices=range(1, 17), default=10)
    args = cli.parse_args()
    if args.mode == "live" and args.key_file is None:
        cli.error("live mode requires --key-file")
    args.output.mkdir(parents=True, exist_ok=True)
    for name in ("groupmem-selection-fusion-20261208", "groupmem-scoped-followup-20261208"):
        sys.path.insert(0, str(args.assets.resolve() / name))
    with (args.output / ".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        rows, baseline_file = base(args.assets)
        roster = manifest(args, rows, baseline_file)
        if args.mode == "seal":
            seal(args, rows, roster)
            return 0
        engine, frame = prepared(args, rows, roster)
        if args.mode == "preflight":
            print(f"Verified {len(roster['cases'])} cases for {frame[0].MODEL}; live cap CNY {CAP}.", flush=True)
            return 0
        if args.mode == "live" and not engine.live(frame, args.key_file, args.workers, len(roster["cases"])):
            return 2
        if not engine.audit(frame):
            return 1
        audit = read(engine.OUT / "audit.json")
        assert audit["response_replay"] == audit["saved_receipts"]
        comparisons(engine, frame, args)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
