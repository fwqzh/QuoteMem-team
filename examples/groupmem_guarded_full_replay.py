"""Run the frozen disagreement check on every case in two authenticated answer archives."""

import argparse
from decimal import Decimal
import fcntl
from pathlib import Path
import sys

from examples import groupmem_guarded_reader as guard
from examples.groupmem import CORPORA, REVISION
from examples.groupmem_answer_provenance import MODEL, PROVIDER, legacy_digest, load_run, pinned_prompts, verify_answer
from examples.groupmem_claim_review import ReviewSources
from examples.groupmem_contrast_abstention_trial import ARCHIVES, BASELINE, CONTRAST, REVIEW
from examples.groupmem_evidence_routes_trial import domain_config, read, sha
from quotemem_team.store import digest


STUDIES = (CONTRAST, "groupmem-contrast-abstention-repeat-20261210")
ROOTS = dict(zip(("best", "repeat", "dec8", "rewrite"), (BASELINE, *ARCHIVES), strict=True))
RUN_CAP = Decimal("5")
PROJECT_CAP = Decimal("850")
ARMS = ("ordinary", "guarded_recheck")


def prior_studies(assets, engine, sources):
    caches, seals, pilots, audits = {}, {}, {}, []
    for primary, name in zip(("best", "repeat"), STUDIES, strict=True):
        folder = assets / name
        audit, protocol = read(folder / "audit.json"), read(folder / "protocol.json")
        for file, checksum in audit["sha256"].items():
            if sha(folder / file) != checksum:
                raise ValueError(f"Prior study checksum mismatch for {name}/{file}")
        assert audit["complete"] == audit["expected"] == len(protocol["cases"])
        assert audit["response_replay"] == audit["saved_receipts"]
        assert protocol["model"] == MODEL and protocol["review_sha256"] == digest(guard.REVIEW)
        assert protocol["baseline"] == sources[primary].proof
        if audits:
            assert protocol["prior_ledger"] == seals["best"]
        receipts = engine.load_stream(folder / "requests.jsonl")
        caches[primary] = {row["hash"]: (row["reply"], row["end"]) for row in receipts}
        assert len(caches[primary]) == len(receipts) == audit["saved_receipts"]
        seals[primary] = sha(folder / "audit.json")
        pilots[primary] = set(protocol["cases"])
        audits.append(audit)
    return caches, seals, pilots, Decimal(audits[-1]["cumulative_upper_cny"])


def evaluate(composite, prompts, parser, task, base, packet, network):
    primary, case = composite.split("|", 1)
    alternatives, original, cache, pilot = packet
    query, asker, reference = task
    hits = []

    def request(stage, system, user, thinking, limit):
        old_stage = stage
        if primary == "best" and stage.startswith("guarded_recheck"):
            old_stage = stage.replace("guarded_recheck", "original_recheck", 1)
        stamp = digest([case, old_stage, system, user, thinking, limit])
        if stamp in cache:
            hits.append(stamp)
            return cache[stamp]
        return network(composite, stage, system, user, thinking, limit)

    decision = guard.review_answer(query, asker, base["answer"], alternatives, original, request)
    prior = {"correct": base["correct"], "answer": base["answer"], "extra_tokens": 0}
    candidate = prior
    if decision.answer != prior["answer"]:
        rubric = f"Question:\n{query}\n\nGold Answer:\n{reference}\n\nAgent Answer:\n{decision.answer}\n"
        for suffix, limit in (("", 2048), ("_retry", 4096)):
            reply, end = request("judge_abstention" + suffix, prompts["judge"], rubric, False, limit)
            correct = parser["parse_judgment"](reply)
            if correct is not None and end != "length":
                break
        else:
            raise ValueError("Missing a complete judge verdict")
        candidate = {"correct": bool(correct), "answer": decision.answer, "extra_tokens": 0}
    return {"case": composite, "category": base["category"], "baseline_correct": prior["correct"],
            "arms": dict(zip(ARMS, (prior, candidate), strict=True)), "reviewed": decision.reviewed,
            "changed_answer": decision.answer != prior["answer"], "kept_date": decision.kept_date,
            "witness": [decision.source, decision.quote] if decision.source else [],
            "matched_requests": hits, "in_prior_pilot_for_this_primary": pilot}


def prepare(args, engine):
    prompts, parser = pinned_prompts(args.dataset_dir)
    runs = {name: load_run(args.assets / path, prompts) for name, path in ROOTS.items()}
    caches, seals, pilots, spent = prior_studies(args.assets, engine, runs)
    if spent + RUN_CAP > PROJECT_CAP:
        raise ValueError("Remaining project budget below the run cap")
    provider_path = args.assets / PROVIDER
    assert all(run.proof["provider"] == sha(provider_path) for run in runs.values())
    assert guard.REVIEW == REVIEW
    provider = engine.load("guarded_full_provider", provider_path)
    assert provider.MODEL == MODEL
    provider.CAP = int(RUN_CAP * engine.UNITS)
    provider.peak = lambda now: True
    engine.OUT, engine.ARM, engine.TOTAL, engine.CAP = args.output, ARMS, PROJECT_CAP, RUN_CAP
    engine.evaluate = evaluate
    tasks, baseline, packets, roster, sources = {}, {}, {}, set(), {}
    for domain in CORPORA:
        archive, questions = domain_config(args.dataset_dir, domain)
        resolver = ReviewSources(archive)
        for case, question in questions.items():
            assert case not in roster
            roster.add(case)
            for name, run in runs.items():
                row = run.rows[case]
                verify_answer(run, case, ("",), question, row["evidence"], row, prompts, parser)
                assert row["category"] == case.rsplit("/", 1)[1].rsplit("_", 1)[0]
            for name in ("best", "repeat"):
                row = runs[name].rows[case]
                key = f"{name}|{case}"
                others = [run.rows[case]["answer"] for other, run in runs.items() if other != name]
                original = resolver.packets(row["evidence"]) if guard.needs_review(row["answer"], others) else []
                if original:
                    sources[key] = digest(original)
                packets[key] = (others, original, caches[name], case in pilots[name])
                tasks[key] = (question.query.partition(": ")[2], question.asker, question.answer)
                baseline[key] = row
        print(f"Verified {domain} reader and judge receipts for all four archives", flush=True)
    assert len(roster) == 715 and all(roster == run.rows.keys() for run in runs.values())
    files = [Path(__file__), Path(guard.__file__), Path(engine.__file__)]
    files.extend(Path(guard.__file__).with_name(f"groupmem_{name}.py") for name in
                 ("archive_agent", "archive_answerability", "claim_review", "bridges", "answer_provenance"))
    protocol = {"cases": sorted(tasks), "model": MODEL, "dataset": REVISION, "arms": list(ARMS),
                "primary": ["best", "repeat"], "alternative_policy": "all other three fixed archives",
                "archives": {key: val.proof for key, val in runs.items()}, "archive_paths": ROOTS,
                "prior_audits": seals, "reviewed_source_packet_hashes": sources, "prior_cny": str(spent),
                "run_cap_cny": str(RUN_CAP), "total_cap_cny": str(PROJECT_CAP),
                "prompts_sha256": legacy_digest(prompts), "review_sha256": digest(guard.REVIEW),
                "code_sha256": {path.name: sha(path) for path in files},
                "promotion_rule": "gain on both archives and no loss of previously correct answerable cases"}
    engine.freeze(args.output / "protocol.json", protocol)
    print(f"Sealed {len(tasks)} paired observations, {len(sources)} reviews", flush=True)
    return provider, prompts, parser, tasks, baseline, packets, protocol


def main():
    if not __debug__:
        raise RuntimeError("Archive verification requires Python assertions")
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("mode", choices=("live", "audit", "preflight"))
    for name in ("assets", "dataset-dir", "output"):
        cli.add_argument("--" + name, type=Path, required=True)
    cli.add_argument("--key-file", type=Path)
    args = cli.parse_args()
    if args.mode == "live" and args.key_file is None:
        cli.error("live mode requires --key-file")
    args.assets = args.assets.resolve()
    args.output.mkdir(parents=True, exist_ok=True)
    sys.path.insert(0, str(args.assets / "groupmem-scoped-followup-20261208"))
    import paired as engine

    with (args.output / ".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        data = prepare(args, engine)
        if args.mode == "preflight":
            return
        if args.mode == "live" and not engine.live(data, args.key_file, 6, len(data[-1]["cases"])):
            raise SystemExit(2)
        if not engine.audit(data):
            raise SystemExit(2)


if __name__ == "__main__":
    main()
