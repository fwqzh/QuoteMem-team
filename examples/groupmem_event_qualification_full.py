"""Replay all 715 frozen contexts with and without qualified event evidence."""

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
from examples.groupmem_event_qualification_answer_trial import ARMS, TOTAL
from examples.groupmem_reader_coverage_trial import fast_tokenizer
from quotemem_team.store import digest


SOURCE = "groupmem-event-linked-qualification-20261210"
SEED = 2026121063
FULL_CAP = Decimal("39.00")


def prepare(args, engine):
    rows, baseline = base(args.assets)
    linked = args.assets / SOURCE
    packet_file = linked / "packets.json"
    proof = read(linked / "seal.json")
    assert proof["baseline"] == sha(baseline) and proof["packets"] == sha(packet_file)
    packets = read(packet_file)
    assert rows.keys() == packets.keys()
    measure = fast_tokenizer(args.assets)
    tasks, evidence = {}, {}
    triggered = 0
    for domain in CORPORA:
        archive, questions = domain_config(args.dataset_dir, domain)
        read_sources = ReviewSources(archive)
        for key, question in questions.items():
            tasks[key] = {"question": question.query.partition(": ")[2],
                          "asking_user_id": question.asker, "answer": question.answer}
            prefix = rows[key]["evidence"]
            before = measure(prefix)
            assert before == rows[key]["reader_tokens"]
            item = packets[key]["linked_event"]
            ids = [entry["node"] for entry in item["selected"]]
            assert all(entry["range"] is None for entry in item["selected"])
            assert len(ids) == len(set(ids)) <= 6
            if ids:
                seen = {entry["node"] for entry in read_sources.packets(prefix)} | set(rows[key]["opened"])
                assert not seen.intersection(ids)
            context = [*prefix, *(render_selection(archive, node)[0] for node in ids)]
            assert measure(context) - before == item["tokens"] <= READ_TOKENS
            evidence[key] = {
                "ordinary": {"context": prefix, "new_nodes": [], "extra_tokens": 0},
                "linked_event": {"context": context, "new_nodes": ids, "extra_tokens": item["tokens"]},
            }
            triggered += bool(ids)
    assert len(tasks) == len(evidence) == 715 and tasks.keys() == evidence.keys() == rows.keys()
    roster = sorted(tasks)
    Random(SEED).shuffle(roster)
    prior_path = linked / "paired/audit.json"
    pilot = read(prior_path)
    assert pilot["complete"] == 24 and pilot["response_replay"] == pilot["saved_receipts"]
    spent = Decimal(pilot["cumulative_upper_cny"])
    cap = min(FULL_CAP, TOTAL - spent)
    assert cap > 0
    provider_path = args.assets / "groupmem-v4-flash-0731-20261203/run.py"
    grader_path = args.assets / "groupmem-update-trails-20261204/paid.py"
    provider = engine.load("qualified_full_provider", provider_path)
    provider.CAP, provider.peak = int(cap * engine.UNITS), lambda now: True
    prompts, parser = engine.load("qualified_full_grader", grader_path).prompts_and_parser()
    pinned = read(args.assets / "groupmem-minilm-full-20261210/full/protocol.json")
    hasher = engine.load("qualified_full_prompt_hash", args.assets / "groupmem-preview-full-812b83c-20261205/run.py")
    assert provider.MODEL == pinned["model"] and hasher.digest(prompts) == pinned["prompts_sha256"]
    engine.OUT, engine.ARM, engine.CAP, engine.TOTAL = args.output, ARMS, cap, TOTAL
    protocol = {"cases": roster, "arms": ARMS, "triggered": triggered, "seed": SEED, "model": provider.MODEL,
                "prior_cny": str(spent), "run_cap_cny": str(cap), "project_cap_cny": str(TOTAL),
                "dataset": "461f00c3e8a1a4a3a2ed5814b729014502c4702f",
                "selection": "Frozen baseline retrieval with locally qualified event evidence; fresh answer and judge.",
                "reuse": "Identical contexts share one newly generated answer and its grade within the case.",
                "inputs": proof, "prior_ledger": sha(prior_path), "baseline": sha(baseline),
                "evidence": digest(evidence), "prompts_sha256": pinned["prompts_sha256"],
                "file_hashes": {str(path): sha(path) for path in (Path(__file__), provider_path, grader_path)}}
    write(args.output / "protocol.json", protocol)
    return provider, prompts, parser, tasks, rows, evidence, protocol


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("mode", choices=("preflight", "live", "audit"))
    for name in ("assets", "dataset-dir", "output"):
        cli.add_argument(f"--{name}", type=Path, required=True)
    cli.add_argument("--workers", type=int, choices=range(1, 21), default=12)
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
            print(f"Sealed 715 cases, {frame[-1]['triggered']} with added evidence, cap CNY {engine.CAP}.", flush=True)
            return 0
        if args.mode == "live" and not engine.live(frame, args.key_file, args.workers, 715):
            return 2
        if not engine.audit(frame):
            return 1
        audit = read(engine.OUT / "audit.json")
        assert audit["response_replay"] == audit["saved_receipts"]
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
