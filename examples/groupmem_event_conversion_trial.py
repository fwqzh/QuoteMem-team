"""Measure answer conversion on the retrospective event-index evidence hits."""

import argparse
from decimal import Decimal
import fcntl
from pathlib import Path
import sys

from examples.groupmem import CORPORA
from examples.groupmem_bge_segments import READ_TOKENS, reader_packet
from examples.groupmem_claim_review import ReviewSources
from examples.groupmem_evidence_routes_trial import base, domain_config, read, sha, write
from examples.groupmem_reader_coverage_trial import fast_tokenizer
from examples.groupmem_subject_links_trial import DEPTH
from quotemem_team.store import digest


ARMS = ("ordinary", "event_keys")
CAP = Decimal("1.50")
TOTAL = Decimal("750")
INDEX = "groupmem-event-index-20261210"


def prepare(args, engine):
    rows, baseline = base(args.assets)
    root = args.assets / INDEX
    audit_path = root / "offline-audit.json"
    offline = read(audit_path)
    assert offline["api_calls"] == 0 and len(offline["cases"]) == len(rows)
    cases = sorted(key for key, details in offline["cases"].items()
                   if "miss_with_missing_phrase" in details["groups"] and details["new"]["event_keys"])
    assert len(cases) == 9 and all(not rows[key]["correct"] for key in cases)
    tasks, packets = {}, {}
    count = fast_tokenizer(args.assets)
    for domain in CORPORA:
        archive, questions = domain_config(args.dataset_dir, domain)
        source = root / domain.lower() / "rankings.json"
        proof = offline["manifests"][domain]
        assert proof["baseline"] == sha(baseline) and proof["rankings"] == sha(source)
        ranks = read(source)
        resolver = ReviewSources(archive)
        for key in sorted(questions.keys() & set(cases)):
            question = questions[key]
            tasks[key] = {"question": question.query.partition(": ")[2],
                          "asking_user_id": question.asker, "answer": question.answer}
            prefix = rows[key]["evidence"]
            route = ranks[key]["event_keys"]
            visible = {item["node"] for item in resolver.packets(prefix)} | set(rows[key]["opened"])
            assert count(prefix) == rows[key]["reader_tokens"] and not visible.intersection(route["ranked"])
            evidence, selected, extra = reader_packet(prefix, route["ranked"][:DEPTH], archive, count)
            assert selected == route["packed"] and extra == route["extra"] <= READ_TOKENS
            packets[key] = {
                "ordinary": {"context": prefix, "new_nodes": [], "extra_tokens": 0},
                "event_keys": {"context": evidence, "new_nodes": [entry["node"] for entry in selected],
                               "extra_tokens": extra},
            }
    assert tasks.keys() == packets.keys() == set(cases)
    prior_ledger = root / "paired/audit.json"
    prior_audit = read(prior_ledger)
    assert prior_audit["complete"] == 32 and prior_audit["response_replay"] == prior_audit["saved_receipts"]
    prior = Decimal(prior_audit["cumulative_upper_cny"])
    assert prior + CAP <= TOTAL
    provider_path = args.assets / "groupmem-v4-flash-0731-20261203/run.py"
    grader_path = args.assets / "groupmem-update-trails-20261204/paid.py"
    provider = engine.load("event_conversion_provider", provider_path)
    provider.CAP, provider.peak = int(CAP * engine.UNITS), lambda now: True
    prompts, parser = engine.load("event_conversion_grader", grader_path).prompts_and_parser()
    hasher = engine.load("event_conversion_prompt_hash", args.assets / "groupmem-preview-full-812b83c-20261205/run.py")
    previous = read(args.assets / "groupmem-minilm-full-20261210/full/protocol.json")
    assert provider.MODEL == previous["model"] and hasher.digest(prompts) == previous["prompts_sha256"]
    engine.OUT, engine.ARM, engine.CAP, engine.TOTAL = args.output, ARMS, CAP, TOTAL
    protocol = {"cases": cases, "arms": ARMS, "model": provider.MODEL, "prior_cny": str(prior),
                "run_cap_cny": str(CAP), "project_cap_cny": str(TOTAL), "prior_ledger": sha(prior_ledger),
                "baseline": sha(baseline), "offline_audit": sha(audit_path),
                "evidence": digest(packets), "prompts_sha256": previous["prompts_sha256"],
                "sample": "Retrospective prior misses whose sealed event supplement newly contains a reference phrase.",
                "files_sha256": {str(path): sha(path) for path in (Path(__file__), provider_path, grader_path)}}
    write(engine.OUT / "protocol.json", protocol)
    return provider, prompts, parser, tasks, rows, packets, protocol


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("mode", choices=("preflight", "live", "audit"))
    for name in ("assets", "dataset-dir", "output"):
        cli.add_argument(f"--{name}", type=Path, required=True)
    cli.add_argument("--key-file", type=Path)
    args = cli.parse_args()
    if args.mode == "live" and args.key_file is None:
        cli.error("live mode requires --key-file")
    for name in ("groupmem-selection-fusion-20261208", "groupmem-scoped-followup-20261208"):
        sys.path.insert(0, str(args.assets.resolve() / name))
    import paired as engine

    args.output.mkdir(exist_ok=True, parents=True)
    with (args.output / ".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        frame = prepare(args, engine)
        if args.mode == "preflight":
            print(f"Sealed {len(frame[-1]['cases'])} retrospective pairs, cap CNY {CAP}.", flush=True)
            return 0
        if args.mode == "live" and not engine.live(frame, args.key_file, 4, len(frame[-1]["cases"])):
            return 2
        if not engine.audit(frame):
            return 1
        audit = read(engine.OUT / "audit.json")
        assert audit["response_replay"] == audit["saved_receipts"]
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
