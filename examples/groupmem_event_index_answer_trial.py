"""Compare archived event keys and dense retrieval with fresh paired answers."""

import argparse
from decimal import Decimal
import fcntl
from pathlib import Path
import sys

from examples.groupmem import CORPORA
from examples.groupmem_bge_segments import READ_TOKENS, render_selection
from examples.groupmem_claim_review import ReviewSources
from examples.groupmem_evidence_routes_trial import base, domain_config, read, sha, write
from examples.groupmem_reader_coverage_trial import fast_tokenizer
from examples.groupmem_subject_links_trial import DEPTH
from quotemem_team.store import digest


ARMS = ("dense", "event_keys", "ordinary")
CAP = Decimal("5.75")
TOTAL = Decimal("750")
PRIOR = "groupmem-independent-bank-20261210/paired/audit.json"


def prepare(args, engine):
    rows, baseline = base(args.assets)
    roster_path = args.output / "validation-roster.json"
    roster = read(roster_path)
    cases = set(roster["cases"])
    assert len(cases) == len(roster["cases"]) == 32
    for path, fingerprint in roster["excluded_prior_cohorts"].items():
        excluded = args.assets / Path(path).relative_to("bench-results")
        assert sha(excluded) == fingerprint and not cases.intersection(read(excluded)["cases"])
    tasks, evidence, ranks = {}, {}, {}
    measure = fast_tokenizer(args.assets)
    for domain in CORPORA:
        archive, questions = domain_config(args.dataset_dir, domain)
        target = args.output / domain.lower()
        path = target / "rankings.json"
        proof = read(target / "rankings-proof.json")
        ranks[domain] = sha(path)
        assert proof["baseline"] == sha(baseline) and proof["rankings"] == ranks[domain]
        ranked = read(path)
        resolver = ReviewSources(archive)
        for key in sorted(cases & questions.keys()):
            question, prefix = questions[key], rows[key]["evidence"]
            tasks[key] = {"question": question.query.partition(": ")[2],
                          "asking_user_id": question.asker, "answer": question.answer}
            tokens = measure(prefix)
            assert tokens == rows[key]["reader_tokens"]
            visible = {packet["node"] for packet in resolver.packets(prefix)} | set(rows[key]["opened"])
            contexts = evidence[key] = {"ordinary": {"context": prefix, "new_nodes": [], "extra_tokens": 0}}
            for arm in ARMS[:2]:
                route = ranked[key][arm]
                selected = route["packed"]
                ids = [item["node"] for item in selected]
                assert len(ids) == len(set(ids)) <= 10 and not visible.intersection(ids)
                assert all(item["range"] is None for item in selected) and set(ids) <= set(route["ranked"][:DEPTH])
                text = [*prefix, *(render_selection(archive, node)[0] for node in ids)]
                assert measure(text) - tokens == route["extra"] <= READ_TOKENS
                contexts[arm] = {"context": text, "new_nodes": ids, "extra_tokens": route["extra"]}
    assert tasks.keys() == evidence.keys() == cases

    ledger = args.assets / PRIOR
    old = read(ledger)
    assert old["complete"] == old["expected"] == 48 and old["response_replay"] == old["saved_receipts"]
    prior = Decimal(old["cumulative_upper_cny"])
    assert prior + CAP <= TOTAL
    provider_path = args.assets / "groupmem-v4-flash-0731-20261203/run.py"
    grader_path = args.assets / "groupmem-update-trails-20261204/paid.py"
    provider = engine.load("event_index_provider", provider_path)
    provider.CAP, provider.peak = int(CAP * engine.UNITS), lambda now: True
    prompts, parser = engine.load("event_index_grader", grader_path).prompts_and_parser()
    hasher = engine.load("event_index_hasher", args.assets / "groupmem-preview-full-812b83c-20261205/run.py")
    previous = read(args.assets / "groupmem-minilm-full-20261210/full/protocol.json")
    assert provider.MODEL == previous["model"] and hasher.digest(prompts) == previous["prompts_sha256"]
    engine.OUT, engine.ARM, engine.CAP, engine.TOTAL = args.output / "paired", ARMS, CAP, TOTAL
    engine.OUT.mkdir(exist_ok=True)
    protocol = {
        "cases": roster["cases"], "arms": ARMS, "model": provider.MODEL,
        "prior_cny": str(prior), "run_cap_cny": str(CAP), "project_cap_cny": str(TOTAL),
        "baseline": sha(baseline), "roster": sha(roster_path), "rankings": ranks,
        "evidence": digest(evidence), "prompts_sha256": previous["prompts_sha256"],
        "prior_ledger": sha(ledger), "answer_max_tokens": 8192, "retry_empty_answer": True,
        "files_sha256": {str(path): sha(path) for path in (Path(__file__), provider_path, grader_path)},
    }
    write(engine.OUT / "protocol.json", protocol)
    return provider, prompts, parser, tasks, rows, evidence, protocol


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("mode", choices=("preflight", "live", "audit"))
    for name in ("assets", "dataset-dir", "output"):
        cli.add_argument(f"--{name}", type=Path, required=True)
    cli.add_argument("--key-file", type=Path)
    cli.add_argument("--workers", type=int, choices=range(1, 13), default=8)
    args = cli.parse_args()
    if args.mode == "live" and args.key_file is None:
        cli.error("live mode requires --key-file")
    for name in ("groupmem-selection-fusion-20261208", "groupmem-scoped-followup-20261208"):
        sys.path.insert(0, str(args.assets.resolve() / name))
    import paired as engine

    with (args.output / ".validation-lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        frame = prepare(args, engine)
        if args.mode == "preflight":
            print(f"Sealed {len(frame[-1]['cases'])} cases for {frame[0].MODEL}, cap CNY {CAP}.", flush=True)
            return 0
        if args.mode == "live" and not engine.live(frame, args.key_file, args.workers, len(frame[-1]["cases"])):
            return 2
        if not engine.audit(frame):
            return 1
        results = read(engine.OUT / "audit.json")
        assert results["response_replay"] == results["saved_receipts"]
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
