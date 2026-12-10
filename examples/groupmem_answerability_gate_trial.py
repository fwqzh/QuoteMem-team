"""Test an evidence-grounded abstention gate against frozen original answers."""

import argparse
from dataclasses import asdict
from decimal import Decimal
import fcntl
from functools import partial
import json
from pathlib import Path
from random import Random
import sys

from examples.groupmem import CORPORA, REVISION
from examples.groupmem_answerability_gate import ABSTAIN, DEFEND, FIND, confirmed_gap, evidence_text, eligible, gap_from_reply
from examples.groupmem_answer_provenance import MODEL, PROVIDER, legacy_digest, load_run, pinned_prompts, verify_answer
from examples.groupmem_claim_review import ReviewSources
from examples.groupmem_context_repeat_trial import RESERVED
from examples.groupmem_evidence_routes_trial import domain_config, read, sha
from quotemem_team.store import digest


BASELINE = "groupmem-minilm-full-20261210/full"
PILOT = "groupmem-answerability-gate-20261210"
PILOT_CAP = Decimal("6.00")
FULL_CAP = Decimal("20.00")
TOTAL = Decimal("850")
SEED = 2026121042
ARMS = ("ordinary", "evidence_gap", "confirmed_gap")
DIAGNOSTIC = {
    "manufacturing/abstention_7", "finance/abstention_9", "finance/abstention_41",
    "manufacturing/abstention_6", "manufacturing/abstention_45", "technology/abstention_27",
    "technology/abstention_38", "manufacturing/abstention_34", "finance/abstention_12",
    "finance/abstention_4", "healthcare/abstention_5", "finance/abstention_19",
    "manufacturing/abstention_37", "manufacturing/abstention_48", "technology/abstention_33",
    "healthcare/abstention_11", "technology/abstention_45", "manufacturing/abstention_35",
}


def evaluate(case, prompts, parser, task, baseline, packets, request, *, archived):
    def call(case, stage, system, user, thinking, limit):
        key = digest([case, stage, system, user, thinking, limit])
        if key in archived:
            return archived[key]
        return request(case, stage, system, user, thinking, limit)

    question, asker, gold = task
    answer = baseline["answer"]
    original = {"correct": baseline["correct"], "answer": answer, "extra_tokens": 0}
    arms = dict.fromkeys(ARMS, original)
    result = {"case": case, "category": baseline["category"], "baseline_correct": baseline["correct"],
              "arms": arms, "gap": None, "confirmation": None}
    if not eligible(answer) or not packets:
        return result

    sources = {f"S{number}": row["body"] for number, row in enumerate(packets, 1)}
    context = f"Question: {question}\nAsking user: {asker}\n\nOriginal messages:\n{evidence_text(packets)}"
    reply, end = call(case, "find_gap", FIND, context, False, 1600)
    if end == "length" or not reply.strip():
        reply, end = call(case, "find_gap_retry", FIND, context, False, 3200)
    gap = gap_from_reply(question, reply, sources) if end != "length" else None
    if gap is None:
        return result

    defense = (f"{context}\n\nExisting answer: {answer}\n"
               f"Reported gap: {gap.reason} at {gap.source}. Witness: {gap.quote}")
    reply, end = call(case, "defend_answer", DEFEND, defense, True, 8192)
    if end == "length" or not reply.strip():
        reply, end = call(case, "defend_answer_retry", DEFEND, defense, False, 8192)
    confirmation = confirmed_gap(question, reply, sources, gap) if end != "length" else None

    grade_input = f"Question:\n{question}\n\nGold Answer:\n{gold}\n\nAgent Answer:\n{ABSTAIN}\n"
    for stage, limit in (("judge_gap", 2048), ("judge_gap_retry", 4096)):
        reply, end = call(case, stage, prompts["judge"], grade_input, False, limit)
        verdict = parser["parse_judgment"](reply)
        if end != "length" and verdict is not None:
            break
    else:
        raise ValueError("Incomplete judge verdict")

    abstained = {"correct": bool(verdict), "answer": ABSTAIN, "extra_tokens": 0}
    arms["evidence_gap"] = abstained
    if confirmation is not None:
        arms["confirmed_gap"] = abstained
    return {**result, "gap": asdict(gap), "confirmation": list(confirmation) if confirmation else None}


def select_cases(rows, excluded):
    pools = {"abstention": [], "answerable": []}
    for case, row in sorted(rows.items()):
        if case not in excluded and eligible(row["answer"]):
            group = "abstention" if row["category"] == "abstention" else "answerable"
            pools[group].append(case)
    rng = Random(SEED)
    cases = rng.sample(pools["abstention"], 18) + rng.sample(pools["answerable"], 72)
    rng.shuffle(cases)
    return cases, {name: len(values) for name, values in pools.items()}


def prepare(args, engine):
    prior = args.assets / PILOT
    if args.scope == "full":
        prior = args.assets / "groupmem-answerability-grounding-20261210"
    cap = PILOT_CAP if args.scope == "pilot" else FULL_CAP
    ledger = read(prior / "audit.json")
    if (ledger["complete"] != ledger["expected"] or ledger["response_replay"] != ledger["saved_receipts"]
            or any(sha(prior / name) != value for name, value in ledger["sha256"].items())):
        raise ValueError("The prior usage ledger failed its audit checks")
    spent = Decimal(ledger["cumulative_upper_cny"])
    if spent + cap > TOTAL:
        raise ValueError("The pilot exceeds the remaining project budget")

    archives = {PILOT: args.assets / PILOT}
    if args.scope == "full":
        archives[prior.name] = prior
    archived, signatures = {}, {}
    for name, path in archives.items():
        journal = path / "requests.jsonl"
        checksum = sha(journal)
        if checksum != read(path / "audit.json")["sha256"][journal.name]:
            raise ValueError(f"The prior responses failed their checksum for {name}")
        with journal.open() as source:
            for line in source:
                row = json.loads(line)
                archived[row["hash"]] = (row["reply"], row["end"])
        signatures[name] = checksum

    prompts, parser = pinned_prompts(args.dataset_dir)
    original = load_run(args.assets / BASELINE, prompts)
    excluded = DIAGNOSTIC | set(read(args.assets / RESERVED)["cases"])
    cases, pools = select_cases(original.rows, excluded)
    development = list(cases)
    if args.scope == "full":
        abstention = ledger["groups"]["abstention"]["vs_baseline"]["confirmed_gap"]
        protected = [scores["vs_baseline"]["confirmed_gap"] for name, scores in ledger["groups"].items()
                     if name not in ("all", "abstention")]
        if abstention["new"] - abstention["lost"] < 4 or any(group["lost"] for group in protected):
            raise ValueError("The revised pilot did not qualify for full replay")
        cases = sorted(original.rows)
        Random(SEED).shuffle(cases)
    tasks, packets = {}, {}
    for domain in CORPORA:
        archive, questions = domain_config(args.dataset_dir, domain)
        resolver = ReviewSources(archive)
        for case in sorted(questions.keys() & set(cases)):
            row, question = original.rows[case], questions[case]
            verify_answer(original, case, ("",), question, row["evidence"], row, prompts, parser)
            tasks[case] = (question.query.partition(": ")[2], question.asker, question.answer)
            packets[case] = resolver.packets(row["evidence"])
            if not packets[case]:
                raise ValueError(f"No original evidence for {case}")
    if tasks.keys() != set(cases):
        raise ValueError("The dataset does not cover the frozen pilot")

    provider_path = args.assets / PROVIDER
    if sha(provider_path) != original.proof["provider"]:
        raise ValueError("The original benchmark provider does not match")
    provider = engine.load("answerability_trial_provider", provider_path)
    if provider.MODEL != MODEL:
        raise ValueError("The pilot must use the original answering and judging model")
    provider.CAP = int(cap * engine.UNITS)
    provider.peak = lambda now: True
    engine.OUT, engine.ARM, engine.TOTAL, engine.CAP = args.output, ARMS, TOTAL, cap
    engine.evaluate = partial(evaluate, archived=archived)
    protocol = {
        "cases": cases, "eligible": pools, "excluded": sorted(excluded), "seed": SEED,
        "scope": args.scope, "pilot_and_diagnosis": sorted(set(development) | DIAGNOSTIC),
        "archived_requests": signatures,
        "model": MODEL, "dataset": REVISION, "arms": ARMS, "prior_cny": str(spent),
        "cap_cny": str(cap), "prior_ledger": sha(prior / "audit.json"),
        "baseline": original.proof, "evidence_sha256": digest(packets),
        "prompts_sha256": legacy_digest(prompts), "gate_sha256": digest([FIND, DEFEND, ABSTAIN]),
        "rule": "Prefer two-pass confirmation. Advance if at least four additional abstentions "
                "are correct with zero previously correct answerable cases changed to an error.",
        "driver_sha256": sha(Path(__file__)),
        "gate_code_sha256": sha(Path(__file__).with_name("groupmem_answerability_gate.py")),
        "engine_sha256": sha(Path(engine.__file__)),
    }
    # The journal restores sequences as lists.
    protocol["arms"] = list(ARMS)
    engine.freeze(args.output / "protocol.json", protocol)
    print(f"Sealed {len(cases)} paired cases under CNY {cap}.", flush=True)
    return provider, prompts, parser, tasks, original.rows, packets, protocol


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("mode", choices=("preflight", "live", "audit"))
    cli.add_argument("--scope", choices=("pilot", "full"), default="pilot")
    for name in ("assets", "dataset-dir", "output"):
        cli.add_argument(f"--{name}", required=True, type=Path)
    cli.add_argument("--key-file", type=Path)
    args = cli.parse_args()
    if args.mode == "live" and args.key_file is None:
        cli.error("live mode requires --key-file")
    args.assets = args.assets.resolve()
    sys.path.insert(0, str(args.assets / "groupmem-scoped-followup-20261208"))
    import paired as engine

    args.output.mkdir(parents=True, exist_ok=True)
    with (args.output / ".lock").open("a") as guard:
        fcntl.flock(guard, fcntl.LOCK_EX | fcntl.LOCK_NB)
        data = prepare(args, engine)
        if args.mode == "preflight":
            return
        if args.mode == "live" and not engine.live(data, args.key_file, 8, len(data[-1]["cases"])):
            raise SystemExit(2)
        if not engine.audit(data):
            raise SystemExit(2)


if __name__ == "__main__":
    main()
