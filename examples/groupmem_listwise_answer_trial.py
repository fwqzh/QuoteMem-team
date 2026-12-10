"""Check whether new evidence from local listwise reranking improves DeepSeek answers."""

import argparse
from collections import defaultdict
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
from examples.groupmem_listwise_trial import POOLS
from examples.groupmem_reader_coverage_trial import fast_tokenizer
from quotemem_team.store import digest


CAP = Decimal("3.60")
TOTAL = Decimal("750")
ARMS = ("revision", "listwise")
SEED = 2026121054
LEDGER = "groupmem-event-linked-full-20261210/audit.json"
RANKS = "groupmem-listwise-20261210"


def prepare(args, engine):
    rows, baseline = base(args.assets)
    listwise_root = args.assets / RANKS
    plan_path, audit_path = listwise_root / "plan.json", listwise_root / "audit.json"
    plan, audit = read(plan_path), read(audit_path)
    assert plan["baseline"] == sha(baseline) and audit["plan"] == sha(plan_path)
    revision_file = args.assets / POOLS / "packets.json"
    assert sha(revision_file) == plan["source"]
    revision_pack = read(revision_file)
    cohort = defaultdict(list)
    for key, info in plan["selected"].items():
        if info["cohort"] == "stratified":
            cohort[rows[key]["category"]].append(key)
    rng = Random(SEED)
    controls = sorted(key for group in sorted(cohort) for key in rng.sample(sorted(cohort[group]), 2))
    diagnostic = sorted(key for key, case in audit["cases"].items()
                        if case["eligible"] and plan["selected"][key]["cohort"] == "diagnostic"
                        and set(case["matched"]).intersection(plan["selected"][key]["pool"]))
    assert len(diagnostic) == 18 and len(controls) == 12 and not set(diagnostic).intersection(controls)
    roster = diagnostic + controls
    rng.shuffle(roster)
    count = fast_tokenizer(args.assets)
    tasks, contexts, questions, fingerprints = {}, {}, {}, {}
    for domain in CORPORA:
        archive, domain_cases = domain_config(args.dataset_dir, domain)
        resolver = ReviewSources(archive)
        rank_path = listwise_root / f"{domain.lower()}-ranks.json"
        ranks_sha = sha(rank_path)
        assert read(listwise_root / f"{domain.lower()}-seal.json") == {"plan": sha(plan_path), "rankings": ranks_sha}
        ranks = read(rank_path)
        fingerprints[domain] = ranks_sha
        for key in domain_cases.keys() & set(roster):
            case = questions[key] = domain_cases[key]
            tasks[key] = {"question": case.query.partition(": ")[2], "asking_user_id": case.asker, "answer": case.answer}
            prefix = rows[key]["evidence"]
            seen = {part["node"] for part in resolver.packets(prefix)} | set(rows[key]["opened"])
            before = count(prefix)
            assert before == rows[key]["reader_tokens"]
            records = {"revision": revision_pack[key]["event_plus_revision"], "listwise": ranks[key]["two_orders"]}
            arms = contexts[key] = {}
            for arm, record in records.items():
                nodes = record["packed"]
                assert len(nodes) == len(set(nodes)) <= READ_SOURCES and not seen.intersection(nodes)
                result = [*prefix, *(render_selection(archive, node)[0] for node in nodes)]
                extra = count(result) - before
                assert extra == record["extra"] <= READ_TOKENS
                arms[arm] = {"context": result, "extra_tokens": extra, "new_nodes": nodes}
    assert tasks.keys() == contexts.keys() == set(roster)
    ledger = args.assets / LEDGER
    prior = read(ledger)
    assert prior["complete"] == 715 and prior["saved_receipts"] == prior["response_replay"]
    spent = Decimal(prior["cumulative_upper_cny"])
    assert spent + CAP <= TOTAL
    provider_path = args.assets / PROVIDER
    provider = engine.load("verified_listwise_trial_provider", provider_path)
    assert sha(provider_path) in read(ledger.parent / "protocol.json")["file_hashes"].values()
    assert provider.MODEL == MODEL
    prompts, parser = pinned_prompts(args.dataset_dir)
    agent_prompt = legacy_digest(prompts)
    assert agent_prompt == read(ledger.parent / "protocol.json")["prompts_sha256"]
    provider.CAP, provider.peak = int(CAP * engine.UNITS), lambda now: True
    engine.OUT, engine.ARM, engine.CAP, engine.TOTAL = args.output, ARMS, CAP, TOTAL
    original_evaluate = engine.evaluate

    def evaluate(case, systems, parse, task, baseline, packets, call):
        # Both arms use the historical full reader's exact asker and question formatting.
        canonical = {f"answer_{arm}{ending}": answer_prompt(questions[case], packet["context"], paired=False)
                     for arm, packet in packets.items() for ending in ("", "_retry")}

        def with_canonical_prompt(key, stage, system, user, thinking, limit):
            return call(key, stage, system, canonical.get(stage, user), thinking, limit)

        return original_evaluate(case, systems, parse, task, baseline, packets, with_canonical_prompt)

    engine.evaluate = evaluate
    protocol = {"cases": roster, "diagnostic": diagnostic, "stratified": controls, "seed": SEED,
                "arms": ARMS, "model": MODEL, "dataset": REVISION, "prompts_sha256": agent_prompt,
                "answer_format": "Same as historical full reader; both arms use matched limits and prompts.",
                "prior_cny": str(spent), "run_cap_cny": str(CAP), "project_cap_cny": str(TOTAL),
                "inputs": {"ledger": sha(ledger), "baseline": sha(baseline), "revision_pack": sha(revision_file),
                           "rank_plan": sha(plan_path), "rank_audit": sha(audit_path), "listwise": fingerprints},
                "evidence": digest(contexts), "file_hashes": {
                    "provider": sha(provider_path), "wrapper": sha(Path(__file__)),
                    "paired_engine": sha(Path(engine.__file__)),
                }}
    write(args.output / "protocol.json", protocol)
    return provider, prompts, parser, tasks, rows, contexts, protocol


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("preflight", "live", "audit"))
    for name in ("assets", "dataset-dir", "output"):
        parser.add_argument(f"--{name}", type=Path, required=True)
    parser.add_argument("--key-file", type=Path)
    parser.add_argument("--workers", type=int, choices=range(1, 7), default=4)
    args = parser.parse_args()
    if args.mode == "live" and args.key_file is None:
        parser.error("live mode requires --key-file")
    sys.path.insert(0, str(args.assets.resolve() / "groupmem-scoped-followup-20261208"))
    import paired as engine

    args.output.mkdir(exist_ok=True, parents=True)
    with (args.output / ".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        prepared = prepare(args, engine)
        count = len(prepared[-1]["cases"])
        if args.mode == "preflight":
            print(f"Sealed {count} cases, upper trial cost CNY {CAP}.", flush=True)
            return 0
        if args.mode == "live" and not engine.live(prepared, args.key_file, args.workers, count):
            return 2
        return 0 if engine.audit(prepared) else 1


if __name__ == "__main__":
    raise SystemExit(main())
