"""Compare blinded source verification of each candidate with direct selection."""

import argparse
from collections import defaultdict
from decimal import Decimal
import fcntl
import json
from pathlib import Path
from random import Random
import sys

from examples.groupmem_candidate_evidence import SELECT, normalized_answer, selected_option
from examples.groupmem_candidate_verification import SYSTEM, choose, parse, request
from examples.groupmem_claim_review import ReviewSources
from quotemem_team.store import digest


CAP = Decimal("10")
TOTAL = Decimal("600")
SEED = 12120639
SAMPLE = {"knowledge_update": 16, "abstention": 16, "multi_hop": 10, "term_ambiguity": 8,
          "temporal": 6, "user_implicit": 6}
ARMS = ("direct", "independent", "refutation")
ORDER = ("previous", "current", "enhanced", "channel", "original")
PACK_LIMIT = 7600


def read(path):
    return json.loads(path.read_text())


def options(case, archived):
    unique = {}
    for arm in ORDER:
        text = archived[arm]["answer"]
        key = normalized_answer(text)
        if key:
            unique.setdefault(key, (arm, text))
    chosen = list(unique.values())[:3]
    shown = dict(zip(("A", "B", "C"), sorted(chosen, key=lambda item: digest([SEED, case, item[1]]))))
    fallback, = [label for label, (arm, _) in shown.items() if arm == "previous"]
    return shown, fallback


def prepare(assets, output, engine):
    from compare import CORPORA, EpisodeIndex, FRESH, RESERVE, REVISION, sha, tasks_for, verified

    study_path = assets / "groupmem-independent-candidate-evidence-20261209/run.py"
    study = engine.load("individual_verify_archive", study_path)
    study.BUDGET = PACK_LIMIT
    stored, latest = study.extract_answers()
    skip_files = (
        RESERVE, study_path.parent / "paired/protocol.json",
        assets / "groupmem-source-claims-20261210/protocol.json",
        assets / "groupmem-codex-reference-20261210/paired/protocol.json",
    )
    excluded = {case for path in skip_files for case in read(path)["cases"]}
    strata = defaultdict(list)
    for case in sorted(stored.keys() - excluded):
        if len(options(case, stored[case])[0]) >= 2:
            strata[latest[case]["category"]].append(case)
    rng = Random(SEED)
    cases = [case for kind, size in sorted(SAMPLE.items()) for case in rng.sample(strata[kind], size)]
    rng.shuffle(cases)
    assert len(set(cases)) == sum(SAMPLE.values())

    provider_file = assets / "groupmem-v4-flash-0731-20261203/run.py"
    provider = engine.load("individual_verify_provider", provider_file)
    provider.CAP = int(CAP * engine.UNITS)
    provider.peak = lambda now: True
    assert provider.MODEL == "deepseek-v4-flash-0731"
    grader = engine.load("individual_verify_grader", assets / "groupmem-update-trails-20261204/paid.py")
    prompts, parser = grader.prompts_and_parser()
    frozen = engine.load("individual_verify_fingerprints", study.OLD_BEST / "run.py")
    expected_judge = read(FRESH / "protocol.json")["prompts_sha256"]
    assert frozen.digest(prompts) == expected_judge
    last = assets / "groupmem-source-keys-20261210/audit.json"
    prior = Decimal(read(last)["cumulative_upper_cny"])
    assert prior + CAP <= TOTAL

    tokenizer = FRESH / "tokenizer.zip"
    helper = engine.load("individual_verify_tokens", assets / "groupmem-conversation-windows-20261205/prepare.py")
    count = helper.counter(tokenizer)
    meter = lambda passages: count("\n\n".join(f"[{n}] {value}" for n, value in enumerate(passages, 1)))
    histories = study.archived_contexts(meter, tokenizer, latest, {case: stored[case] for case in cases},
                                       {"counter": count, "digest": frozen.digest})
    packets, tasks = {}, {}
    for domain, (source_hash, _) in CORPORA.items():
        records = tasks_for(domain)
        matching = sorted(set(cases) & records.keys())
        path = Path("groupmem-source/data/final") / domain / f"synthetic_domain_channels_rolevariants_{domain}.json"
        archive = EpisodeIndex(json.loads(verified(path, source_hash)), declared=True)
        resolver = ReviewSources(archive)
        for case in matching:
            show, default = options(case, stored[case])
            choices = {label: text for label, (_, text) in show.items()}
            selected = {policy for policy, _ in show.values()}
            source_lanes = [resolver.packets(histories[case][policy]) for policy in ORDER if policy in selected]
            evidence, sources = study.source_pack(archive, source_lanes, count)
            packets[case] = {"candidates": choices, "default": default, "evidence": evidence,
                             "sources": sources, "tokens": count(evidence)}
            tasks[case] = records[case][1]
    assert packets.keys() == tasks.keys() == set(cases)
    engine.OUT, engine.ARM, engine.CAP, engine.TOTAL = output, ARMS, CAP, TOTAL
    protocol = {
        "cases": cases, "sample": SAMPLE, "model": provider.MODEL, "dataset": REVISION, "seed": SEED,
        "prior_cny": str(prior), "cap_cny": str(CAP), "maximum_evidence_tokens": PACK_LIMIT,
        "policy": "fixed three or fewer candidates with the same original evidence for direct and independent retrieval assertions",
        "progress_gate": "at least five net corrections over direct selection without a net loss on abstention",
        "packets_sha256": digest(packets), "judge": expected_judge,
        "hashes": {str(path): sha(path) for path in (Path(__file__), Path("examples/groupmem_candidate_verification.py"),
                   Path("examples/groupmem_candidate_evidence.py"), study_path, provider_file, last, *skip_files)},
    }
    engine.freeze(output / "protocol.json", protocol)
    baseline = {case: {"category": latest[case]["category"], "correct": stored[case]["previous"]["correct"]}
                for case in cases}
    print(f"Froze {len(cases)} question packets and {sum(len(row['candidates']) for row in packets.values())} alternatives.", flush=True)
    return provider, prompts, parser, tasks, baseline, packets, protocol


def evaluate(case, prompts, parser, item, archived, packet, call):
    question, asker = item["question"], item["asking_user_id"]
    answers, evidence, sources, fallback = (packet[key] for key in ("candidates", "evidence", "sources", "default"))
    # Sort after serialization so resumed runs and offline audits use the same ordering.
    answers = dict(sorted(answers.items()))
    menu = "\n".join(f"{label}: {text}" for label, text in answers.items())
    message = f"Question: {question}\nAsking user: {asker}\n\nCandidates:\n{menu}\n\nOriginal messages:\n{evidence}"
    for suffix, limit in (("", 2200), ("_retry", 3800)):
        raw, end = call(case, "direct" + suffix, SELECT, message, False, limit)
        if raw.strip() and end != "length":
            break
    direct, quotes = selected_option(raw, answers, sources, fallback) if end != "length" else (fallback, ())
    assessments = {}
    for label, answer in answers.items():
        user = request(question, asker, answer, evidence)
        result = None
        for suffix, limit in (("", 2200), ("_retry", 3800)):
            reply, stop = call(case, "verify_" + label + suffix, SYSTEM, user, False, limit)
            if stop != "length" and (result := parse(reply, answer, sources)) is not None:
                break
        assessments[label] = result
    selected = {"direct": direct, "independent": choose(assessments, fallback),
                "refutation": choose(assessments, fallback, require_refutation=True)}
    grades = {}
    for label, answer in answers.items():
        rubric = f"Question:\n{question}\n\nGold Answer:\n{item['answer']}\n\nAgent Answer:\n{answer}\n"
        for suffix in ("", "_retry"):
            raw, end = call(case, "grade_" + label + suffix, prompts["judge"], rubric, False, 2048)
            verdict = parser["parse_judgment"](raw)
            if verdict is not None and end != "length":
                break
        else:
            raise ValueError("Incomplete candidate judgment")
        grades[label] = bool(verdict)
    return {
        "case": case, "category": archived["category"], "baseline_correct": grades[fallback],
        "historical_correct": archived["correct"], "any_correct": any(grades.values()),
        "default": fallback, "grades": grades, "direct_witnesses": [list(value) for value in quotes],
        "assessments": {label: {"verdict": review.verdict, "witnesses": [list(value) for value in review.witnesses]}
                        if review else None for label, review in assessments.items()},
        "arms": {arm: {"label": label, "correct": grades[label], "extra_tokens": 0}
                 for arm, label in selected.items()},
    }


def report(engine, setup, output):
    from compare import load_stream, pair_metrics, write

    assert engine.audit(setup)
    result = read(output / "audit.json")
    assert result["complete"] == result["expected"] == sum(SAMPLE.values())
    assert result["response_replay"] == result["saved_receipts"]
    records = load_stream(output / "pairs.jsonl")
    groups = {"all": records, **{kind: [row for row in records if row["category"] == kind] for kind in SAMPLE}}
    result["diagnostics"] = {}
    for kind, rows in groups.items():
        result["diagnostics"][kind] = {
            "available": sum(row["any_correct"] for row in rows),
            "primary_historical": sum(row["historical_correct"] for row in rows),
            "verification_packets": sum(value is not None for row in rows for value in row["assessments"].values()),
            "refutation_vs_direct": pair_metrics([
                (row["arms"]["direct"]["correct"], row["arms"]["refutation"]["correct"]) for row in rows
            ]),
        }
    write(output / "audit.json", result)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--assets", type=Path, required=True)
    cli.add_argument("--output", type=Path, required=True)
    cli.add_argument("--key-file", type=Path)
    cli.add_argument("--workers", type=int, default=12, choices=range(1, 25))
    cli.add_argument("--audit", action="store_true")
    args = cli.parse_args()
    assets, output = args.assets.resolve(), args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    sys.path.insert(0, str(assets / "groupmem-scoped-followup-20261208"))
    import paired as engine

    engine.evaluate = evaluate
    with (output / ".lock").open("a") as guard:
        fcntl.flock(guard, fcntl.LOCK_EX | fcntl.LOCK_NB)
        setup = prepare(assets, output, engine)
        if args.key_file and not engine.live(setup, args.key_file, args.workers, len(setup[-1]["cases"])):
            return 2
        if args.key_file or args.audit:
            report(engine, setup, output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
