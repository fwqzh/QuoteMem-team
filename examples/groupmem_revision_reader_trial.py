"""Compare decision-document retrieval with fresh, matched DeepSeek readers."""

import argparse
from decimal import Decimal
import fcntl
from pathlib import Path
from random import Random
import sys

from examples.groupmem import CORPORA, REVISION
from examples.groupmem_answer_provenance import MODEL, PROVIDER, answer_prompt, legacy_digest, pinned_prompts
from examples.groupmem_bge_segments import READ_SOURCES, READ_TOKENS, render_selection
from examples.groupmem_claim_review import ReviewSources
from examples.groupmem_evidence_routes_trial import base, domain_config, read, sha, write
from examples.groupmem_reader_coverage_trial import fast_tokenizer
from examples.groupmem_revision_probe import REVISION_PACKETS
from quotemem_team.store import digest


ARMS = ("ordinary", "revision", "event")
CAP = Decimal("10.50")
TOTAL = Decimal("850")
SEED = 2026121089
LEDGER = "groupmem-listwise-answer-20261210"
EXCLUSIONS = (
    "groupmem-candidate-choice-20261206/fresh/frozen-cohort.json",
    f"{LEDGER}/protocol.json",
    "groupmem-missing-update-probe-20261210/paired/protocol.json",
    "groupmem-event-index-20261210/validation-roster.json",
    "groupmem-event-linked-qualification-20261210/paired/protocol.json",
)


def roster(ranked, rows, excluded):
    """Sample activation cases using only registered strata and changed evidence."""
    rng = Random(SEED)
    active = [key for key, record in ranked.items()
              if key not in excluded and record["event_plus_revision"]["packed"] != record["event"]["packed"]]
    selected = []
    for domain in sorted(CORPORA):
        for updates, size in ((True, 8), (False, 4)):
            eligible = sorted(key for key in active if key.startswith(domain.lower() + "/")
                              and (rows[key]["category"] == "knowledge_update") == updates)
            selected.extend(rng.sample(eligible, size))
    rng.shuffle(selected)
    assert len(selected) == len(set(selected)) == 48
    return selected


def prepare(args, engine):
    rows, baseline = base(args.assets)
    source = args.assets / REVISION_PACKETS
    ranking_path = source / "packets.json"
    seal = read(source / "seal.json")
    assert seal["baseline"] == sha(baseline) and seal["packets"] == sha(ranking_path)
    ranked = read(ranking_path)
    excluded = {key for path in EXCLUSIONS for key in read(args.assets / path)["cases"]}
    selected = roster(ranked, rows, excluded)
    meter = fast_tokenizer(args.assets)
    questions, tasks, contexts = {}, {}, {}
    for domain in CORPORA:
        archive, items = domain_config(args.dataset_dir, domain)
        resolver = ReviewSources(archive)
        for key in items.keys() & set(selected):
            case = questions[key] = items[key]
            tasks[key] = {"question": case.query.partition(": ")[2], "asking_user_id": case.asker,
                          "answer": case.answer}
            prefix = rows[key]["evidence"]
            before = meter(prefix)
            assert before == rows[key]["reader_tokens"]
            visible = {entry["node"] for entry in resolver.packets(prefix)} | set(rows[key]["opened"])
            evidence = contexts[key] = {"ordinary": {"context": prefix, "extra_tokens": 0, "new_nodes": []}}
            for arm, label in (("revision", "event_plus_revision"), ("event", "event")):
                record = ranked[key][label]
                nodes = record["packed"]
                assert len(nodes) == len(set(nodes)) <= READ_SOURCES and not visible.intersection(nodes)
                result = [*prefix, *(render_selection(archive, node)[0] for node in nodes)]
                extra = meter(result) - before
                assert extra == record["extra"] <= READ_TOKENS
                evidence[arm] = {"context": result, "extra_tokens": extra, "new_nodes": nodes}
    assert tasks.keys() == contexts.keys() == set(selected)

    ledger = args.assets / LEDGER
    prior = read(ledger / "audit.json")
    prior_protocol = read(ledger / "protocol.json")
    assert prior["complete"] == prior["expected"] == 30 and prior["response_replay"] == prior["saved_receipts"]
    for filename in ("protocol.json", "cost.jsonl", "pairs.jsonl", "requests.jsonl"):
        assert prior["sha256"][filename] == sha(ledger / filename)
    spent = Decimal(prior["cumulative_upper_cny"])
    assert spent + CAP <= TOTAL
    provider_path = args.assets / PROVIDER
    assert sha(provider_path) == prior_protocol["file_hashes"]["provider"]
    provider = engine.load("revision_reader_pinned_provider", provider_path)
    provider.CAP, provider.peak = int(CAP * engine.UNITS), lambda now: True
    prompts, parser = pinned_prompts(args.dataset_dir)
    fingerprint = legacy_digest(prompts)
    assert provider.MODEL == MODEL and fingerprint == prior_protocol["prompts_sha256"]
    engine.OUT, engine.ARM, engine.CAP, engine.TOTAL = args.output, ARMS, CAP, TOTAL
    original = engine.evaluate

    def evaluate(case, systems, parse, task, baseline, packets, call):
        canonical = {arm: answer_prompt(questions[case], packet["context"], paired=False)
                     for arm, packet in packets.items()}

        def with_canonical_prompt(key, stage, system, user, thinking, limit):
            if stage.startswith("answer_"):
                user = canonical[stage.removeprefix("answer_").removesuffix("_retry")]
            return call(key, stage, system, user, thinking, limit)

        return original(case, systems, parse, task, baseline, packets, with_canonical_prompt)

    engine.evaluate = evaluate
    protocol = {
        "cases": selected, "arms": ARMS, "seed": SEED, "dataset": REVISION, "model": MODEL,
        "evidence": digest(contexts), "prompts_sha256": fingerprint,
        "selection": "eight knowledge updates and four other triggered questions in each domain",
        "primary": "revision versus ordinary; event-only comparison isolates the revision slot",
        "prior_cny": str(spent), "run_cap_cny": str(CAP), "project_cap_cny": str(TOTAL),
        "rankings": sha(ranking_path), "baseline": sha(baseline), "prior_ledger": sha(ledger / "audit.json"),
        "excluded": {name: sha(args.assets / name) for name in EXCLUSIONS},
        "file_hashes": {"provider": sha(provider_path), "engine": sha(Path(engine.__file__)),
                        "wrapper": sha(Path(__file__))},
    }
    write(args.output / "protocol.json", protocol)
    return provider, prompts, parser, tasks, rows, contexts, protocol


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("mode", choices=("preflight", "live", "audit"))
    for name in ("assets", "dataset-dir", "output"):
        cli.add_argument(f"--{name}", type=Path, required=True)
    cli.add_argument("--key-file", type=Path)
    cli.add_argument("--workers", type=int, choices=range(1, 7), default=4)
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
            print(f"Sealed {count} questions across three matched readers, upper cost CNY {CAP}.", flush=True)
            return 0
        if args.mode == "live" and not engine.live(prepared, args.key_file, args.workers, count):
            return 2
        return 0 if engine.audit(prepared) else 1


if __name__ == "__main__":
    raise SystemExit(main())
