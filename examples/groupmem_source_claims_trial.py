"""Compare fresh readers over identical, pinned GroupMemBench evidence."""

import argparse
from collections import defaultdict
from dataclasses import asdict
from decimal import Decimal
import fcntl
import json
from pathlib import Path
from random import Random
import sys

from examples.groupmem_claim_review import ReviewSources
from examples.groupmem_episode_index import EpisodeIndex
from examples.groupmem_question_contract import QuestionContract, annotate_answer_request, interpret
from examples.groupmem_source_claims import SYSTEM, request, supported_claim
from quotemem_team.store import digest


ARMS = ("plain", "question_note", "source_claim")
CAP = Decimal("14")
TOTAL = Decimal("600")
SEED = 12102026
SIZES = {"knowledge_update": 42, "abstention": 20, "multi_hop": 10}


def read(path):
    return json.loads(path.read_text())


def prepare(engine, output):
    from compare import CORPORA, FRESH, RESERVE, REVISION, load_stream, sha, tasks_for, verified

    bench = engine.BENCH
    candidate = bench / "groupmem-best-full-20261210"
    prior = Decimal(read(candidate / "comparison.json")["cumulative_upper_cny"])
    assert prior + CAP <= TOTAL
    engine.OUT, engine.ARM, engine.CAP, engine.TOTAL = output, ARMS, CAP, TOTAL
    provider_file = bench / "groupmem-v4-flash-0731-20261203/run.py"
    provider = engine.load("source_claim_provider", provider_file)
    provider.CAP = int(CAP * engine.UNITS)
    provider.peak = lambda now: True
    getter = bench / "groupmem-update-trails-20261204/paid.py"
    prompts, parser = engine.load("source_claim_grade", getter).prompts_and_parser()
    archived = bench / "groupmem-preview-full-812b83c-20261205/run.py"
    fingerprint = engine.load("source_claim_fingerprint", archived).digest
    assert fingerprint(prompts) == read(FRESH / "protocol.json")["prompts_sha256"]
    assert provider.MODEL == read(candidate / "protocol.json")["model"] == "deepseek-v4-flash-0731"

    snapshots = (FRESH, candidate)
    for path in snapshots:
        checksums = read(path / "audit.json")["file_hashes"]
        for name in ("pairs.jsonl", "requests.jsonl", "cost.jsonl"):
            assert sha(path / name) == checksums[name]
    baseline = {row["case"]: row for row in load_stream(FRESH / "pairs.jsonl")}
    latest = {row["case"]: row for row in load_stream(candidate / "pairs.jsonl")}
    assert len(baseline) == len(latest) == 715 and baseline.keys() == latest.keys()

    excluded_files = (
        RESERVE,
        bench / "groupmem-question-contract-20261209/paired/protocol.json",
        bench / "groupmem-question-contract-confirmation-20261209/paired/protocol.json",
    )
    excluded = {case for path in excluded_files for case in read(path)["cases"]}
    groups = defaultdict(list)
    for case in sorted(baseline.keys() - excluded):
        groups[baseline[case]["category"]].append(case)
    rand = Random(SEED)
    cases = [case for group, size in sorted(SIZES.items()) for case in rand.sample(groups[group], size)]
    rand.shuffle(cases)
    assert len(set(cases)) == sum(SIZES.values())
    selected = set(cases)
    planned = defaultdict(dict)
    for row in load_stream(candidate / "requests.jsonl"):
        if row["stage"] in {"plan", "plan_retry"} and row["case"] in selected:
            planned[row["case"]][row["stage"]] = row

    tasks, evidence = {}, {}
    for domain, (source_hash, _) in CORPORA.items():
        questions = tasks_for(domain)
        domain_cases = selected & questions.keys()
        if not domain_cases:
            continue
        source = Path("groupmem-source/data/final") / domain / f"synthetic_domain_channels_rolevariants_{domain}.json"
        resolver = ReviewSources(EpisodeIndex(json.loads(verified(source, source_hash)), declared=True))
        for case in sorted(domain_cases):
            item = questions[case][1]
            context = baseline[case]["evidence"]
            assert fingerprint(context) == baseline[case]["evidence_sha256"]

            def plan(stage, system, prompt, thinking, limit):
                saved = planned[case][stage]
                assert fingerprint([case, stage, system, prompt, thinking, limit]) == saved["stamp"]
                return saved["text"], saved["finish"]

            note = interpret(item["question"], plan)
            assert (note.render() if note else None) == latest[case]["question_notes"]
            evidence[case] = {
                "context": context,
                "note": asdict(note) if note else None,
                "sources": resolver.packets(context),
            }
            tasks[case] = item
    assert tasks.keys() == evidence.keys() == set(cases)
    protocol = {
        "cases": cases, "seed": SEED, "model": provider.MODEL, "dataset": REVISION,
        "prior_cny": str(prior), "cap_cny": str(CAP), "project_cap_cny": str(TOTAL),
        "sample": SIZES, "arms": list(ARMS),
        "source_claim_gate": "at least five net more correct than plain, with no net abstention loss",
        "notes": "reuse the frozen question-only note with the exact December 8 passages",
        "source_claim": "resolve the same displayed evidence into original message bodies; fall back on invalid packets",
        "primary": "fresh plain vs. note on identical passages; source claim reader vs. fresh plain",
        "packets_sha256": digest(evidence),
        "hashes": {str(path): sha(path) for path in (
            Path(__file__), Path("examples/groupmem_source_claims.py"),
            Path("examples/groupmem_question_contract.py"), Path("examples/groupmem_claim_review.py"),
            provider_file, getter, candidate / "comparison.json", candidate / "requests.jsonl",
            FRESH / "pairs.jsonl", *excluded_files,
        )},
    }
    engine.freeze(output / "protocol.json", protocol)
    print(f"Verified {len(cases)} fixed evidence inputs and archived notes.", flush=True)
    return provider, prompts, parser, tasks, baseline, evidence, protocol


def evaluate(case, prompts, parser, item, base, packet, call):
    question, asker = item["question"], item["asking_user_id"]
    prefix = f"Asking user: {asker}\n\n" if asker else ""
    numbered = "\n\n".join(f"[{index}] {text}" for index, text in enumerate(packet["context"], 1))
    plain = f"{prefix}Question:\n{question}\n\nRetrieved passages:\n{numbered}\n\nAnswer the question using the retrieved passages."
    note = QuestionContract(**packet["note"]) if packet["note"] is not None else None
    annotated = annotate_answer_request(question, plain, note)
    originals = packet["sources"]
    answers, choices, grades = {}, {}, {}

    def standard(arm, user):
        if user not in answers:
            for suffix, thinking in (("", True), ("_retry", False)):
                raw, end = call(case, "answer_" + arm + suffix, prompts["agent"], user, thinking, 8192)
                _, answer = parser["split_reasoning_and_final"](raw)
                if answer and end != "length":
                    break
            else:
                raise ValueError("Incomplete reader answer")
            answers[user] = answer
        return answers[user]

    conditions = ("plain", "question_note")
    for arm in conditions if int(digest(case)[0], 16) % 2 else reversed(conditions):
        choices[arm] = standard(arm, plain if arm == "plain" else annotated)
    for suffix, thinking in (("", True), ("_retry", False)):
        raw, end = call(case, "answer_source_claim" + suffix, SYSTEM,
                        request(question, asker, originals), thinking, 8192)
        if raw.strip() and end != "length":
            break
    claim = supported_claim(raw, originals) if end != "length" else None
    choices["source_claim"] = claim.answer if claim else choices["plain"]
    for answer in dict.fromkeys(choices.values()):
        judge = f"Question:\n{question}\n\nGold Answer:\n{item['answer']}\n\nAgent Answer:\n{answer}\n"
        for suffix in ("", "_retry"):
            raw, end = call(case, f"judge_{len(grades)}{suffix}", prompts["judge"], judge, False, 2048)
            correct = parser["parse_judgment"](raw)
            if correct is not None and end != "length":
                break
        else:
            raise ValueError("Incomplete judge verdict")
        grades[answer] = bool(correct)
    return {
        "case": case, "category": base["category"], "baseline_correct": base["correct"],
        "has_note": note is not None,
        "claim": [list(citation) for citation in claim.citations] if claim else None,
        "arms": {arm: {"answer": answer, "correct": grades[answer], "extra_tokens": 0}
                 for arm, answer in choices.items()},
    }


def audit(engine, setup, output):
    from compare import load_stream, pair_metrics, sha, write

    assert engine.audit(setup)
    report = read(output / "audit.json")
    rows = load_stream(output / "pairs.jsonl")
    assert len(rows) == len(setup[-1]["cases"]) == report["complete"] == report["expected"]
    assert report["response_replay"] == report["saved_receipts"]
    grouped = {"all": rows, **{key: [row for row in rows if row["category"] == key] for key in SIZES}}
    report["source_claim_vs_plain"] = {
        group: pair_metrics([(row["arms"]["plain"]["correct"], row["arms"]["source_claim"]["correct"]) for row in cases])
        for group, cases in grouped.items()
    }
    report["validated_claims"] = sum(row["claim"] is not None for row in rows)
    report["valid_question_notes"] = sum(row["has_note"] for row in rows)
    report["bench_run_sha256"] = sha(Path(__file__))
    write(output / "audit.json", report)
    return report


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--assets", type=Path, required=True)
    cli.add_argument("--output", type=Path, required=True)
    cli.add_argument("--key-file", type=Path)
    cli.add_argument("--workers", type=int, default=12, choices=range(1, 25))
    cli.add_argument("--audit", action="store_true")
    args = cli.parse_args()
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    sys.path.insert(0, str(args.assets.resolve() / "groupmem-scoped-followup-20261208"))
    import paired as engine

    engine.evaluate = evaluate
    with (output / ".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        setup = prepare(engine, output)
        if args.key_file and not engine.live(setup, args.key_file, args.workers, len(setup[-1]["cases"])):
            return 2
        if args.key_file or args.audit:
            audit(engine, setup, output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
