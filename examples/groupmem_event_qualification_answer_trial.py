"""Compare fresh reads on independently sampled cases that trigger linked event evidence."""

import argparse
from decimal import Decimal
import fcntl
from pathlib import Path
from random import Random
import sys

from examples.groupmem import CORPORA
from examples.groupmem_bge_segments import READ_TOKENS, render_selection
from examples.groupmem_claim_review import ReviewSources
from examples.groupmem_evidence_routes_trial import base, domain_config, read, sha, write
from examples.groupmem_reader_coverage_trial import fast_tokenizer
from quotemem_team.store import digest


ARMS = ("ordinary", "linked_event")
CAP = Decimal("2.25")
TOTAL = Decimal("750")
SEED = 2026121062
PER_DOMAIN = 6
EXCLUSIONS = (
    "groupmem-candidate-choice-20261206/fresh/frozen-cohort.json",
    "groupmem-missing-update-probe-20261210/paired/protocol.json",
    "groupmem-independent-bank-20261210/paired/protocol.json",
    "groupmem-event-index-20261210/paired/protocol.json",
    "groupmem-event-conversion-20261210/protocol.json",
)


def prepare(args, engine):
    rows, baseline = base(args.assets)
    ranked_file = args.output / "packets.json"
    proof = read(args.output / "seal.json")
    assert proof["packets"] == sha(ranked_file) and proof["baseline"] == sha(baseline)
    qualified = read(ranked_file)
    assert qualified.keys() == rows.keys()
    excluded = {case for name in EXCLUSIONS for case in read(args.assets / name)["cases"]}
    rng = Random(SEED)
    selected = []
    for domain in sorted(CORPORA):
        active = sorted(key for key in qualified.keys() - excluded if key.startswith(domain.lower() + "/")
                        and qualified[key]["linked_event"]["selected"])
        selected.extend(rng.sample(active, PER_DOMAIN))
    rng.shuffle(selected)
    assert len(set(selected)) == len(selected) == 24
    meter = fast_tokenizer(args.assets)
    tasks, evidence = {}, {}
    for domain in CORPORA:
        archive, questions = domain_config(args.dataset_dir, domain)
        resolver = ReviewSources(archive)
        for key in questions.keys() & set(selected):
            case = questions[key]
            tasks[key] = {"question": case.query.partition(": ")[2], "asking_user_id": case.asker,
                          "answer": case.answer}
            prefix = rows[key]["evidence"]
            visible = {item["node"] for item in resolver.packets(prefix)} | set(rows[key]["opened"])
            packet = qualified[key]["linked_event"]
            ids = [item["node"] for item in packet["selected"]]
            assert len(ids) == len(set(ids)) <= 6 and not visible.intersection(ids)
            assert all(item["range"] is None for item in packet["selected"])
            passages = [*prefix, *(render_selection(archive, node)[0] for node in ids)]
            assert meter(prefix) == rows[key]["reader_tokens"]
            assert meter(passages) - meter(prefix) == packet["tokens"] <= READ_TOKENS
            evidence[key] = {
                "ordinary": {"context": prefix, "extra_tokens": 0, "new_nodes": []},
                "linked_event": {"context": passages, "extra_tokens": packet["tokens"], "new_nodes": ids},
            }
    assert tasks.keys() == evidence.keys() == set(selected)
    prior_path = args.assets / "groupmem-event-conversion-20261210/audit.json"
    prior = read(prior_path)
    assert prior["complete"] == 9 and prior["response_replay"] == prior["saved_receipts"]
    cumulative = Decimal(prior["cumulative_upper_cny"])
    assert cumulative + CAP <= TOTAL
    provider_path = args.assets / "groupmem-v4-flash-0731-20261203/run.py"
    grader_path = args.assets / "groupmem-update-trails-20261204/paid.py"
    provider = engine.load("linked_qualification_provider", provider_path)
    provider.CAP, provider.peak = int(CAP * engine.UNITS), lambda now: True
    prompts, parser = engine.load("linked_qualification_grader", grader_path).prompts_and_parser()
    hasher = engine.load("linked_qualification_hash", args.assets / "groupmem-preview-full-812b83c-20261205/run.py")
    previous = read(args.assets / "groupmem-minilm-full-20261210/full/protocol.json")
    assert provider.MODEL == previous["model"] and hasher.digest(prompts) == previous["prompts_sha256"]
    engine.OUT, engine.ARM, engine.CAP, engine.TOTAL = args.output / "paired", ARMS, CAP, TOTAL
    engine.OUT.mkdir(exist_ok=True)
    protocol = {"cases": selected, "arms": ARMS, "seed": SEED, "per_domain": PER_DOMAIN,
                "selection": "Only qualification activation and domain, excluding earlier diagnostics and pilots.",
                "model": provider.MODEL, "prompts_sha256": previous["prompts_sha256"],
                "baseline": sha(baseline), "inputs": proof, "evidence": digest(evidence),
                "prior_cny": str(cumulative), "run_cap_cny": str(CAP), "project_cap_cny": str(TOTAL),
                "prior_ledger": sha(prior_path), "excluded": {name: sha(args.assets / name) for name in EXCLUSIONS},
                "files_sha256": {str(path): sha(path) for path in (Path(__file__), provider_path, grader_path)}}
    write(engine.OUT / "protocol.json", protocol)
    return provider, prompts, parser, tasks, rows, evidence, protocol


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("mode", choices=("preflight", "live", "audit"))
    for name in ("assets", "dataset-dir", "output"):
        cli.add_argument(f"--{name}", type=Path, required=True)
    cli.add_argument("--workers", type=int, choices=range(1, 7), default=4)
    cli.add_argument("--key-file", type=Path)
    args = cli.parse_args()
    if args.mode == "live" and args.key_file is None:
        cli.error("live mode requires --key-file")
    for name in ("groupmem-selection-fusion-20261208", "groupmem-scoped-followup-20261208"):
        sys.path.insert(0, str(args.assets.resolve() / name))
    import paired as engine

    with (args.output / ".paired-lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        frame = prepare(args, engine)
        if args.mode == "preflight":
            print(f"Sealed {len(frame[-1]['cases'])} triggered cases, cap CNY {CAP}.", flush=True)
            return 0
        if args.mode == "live" and not engine.live(frame, args.key_file, args.workers, len(frame[-1]["cases"])):
            return 2
        if not engine.audit(frame):
            return 1
        audit = read(engine.OUT / "audit.json")
        assert audit["response_replay"] == audit["saved_receipts"]
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
