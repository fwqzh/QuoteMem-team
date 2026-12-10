"""Run a paired comparison of direct and windowed reads of identical originals."""

import argparse
from collections import defaultdict
from decimal import Decimal
import fcntl
from pathlib import Path
from random import Random
import sys

from examples.groupmem import CORPORA
from examples.groupmem_claim_review import ReviewSources
from examples.groupmem_evidence_routes_trial import base, domain_config, read, sha, tokenizer, write
from examples.groupmem_window_reader import MAP_PROMPT, compact_context, parse_findings, window_sources
from quotemem_team.store import digest


ARMS = ("ordinary", "wide", "windowed")
RUN_CAP = Decimal("13.00")
PROJECT_CAP = Decimal("700")
SEED = 12103133
PER_TYPE = 4
DIAGNOSTIC_MAX = 8


def banks(assets):
    reference = assets / "groupmem-depth-selection-20261210/roster.json"
    inputs = read(reference)["inputs"]
    output = {}
    for domain in CORPORA:
        path = assets / "groupmem-contextual-index-20261207" / f"{domain.lower()}-dense-ranks.json"
        if sha(path) != inputs[str(path.resolve())]:
            raise ValueError(f"Ranked source manifest changed for {domain}")
        output.update({case: value["contextual_hybrid"] for case, value in read(path).items()})
    return output


def prepare(args, baseline, baseline_file, measure):
    from measure import contains, literal_evidence

    paths = [args.assets / name for name in (
        "groupmem-candidate-choice-20261206/fresh/frozen-cohort.json",
        "groupmem-depth-selection-20261210/roster.json",
        "groupmem-local-evidence-20261210/answer/protocol.json",
        "groupmem-scoped-reader-frontloaded-20261210/roster.json",
    )]
    excluded = {case for path in paths for case in read(path)["cases"]}
    ranked = banks(args.assets)
    choices = defaultdict(list)
    for case in sorted(ranked.keys() - excluded):
        choices[baseline[case]["category"]].append(case)
    rng = Random(SEED)
    sample = [case for _, cases in sorted(choices.items()) for case in rng.sample(cases, PER_TYPE)]
    write(args.output / "sample.json", {"questions": sample, "seed": SEED,
                                       "exclusions": {str(path.relative_to(args.assets)): sha(path) for path in paths}})

    stage_path = args.assets / "groupmem-relation-index-20261210/stage-diagnostic.json"
    stage = read(stage_path)
    assert stage["full_run_sha256"] == sha(baseline_file)
    diagnostic = {case for case, placement in stage["cases"].items()
                  if placement == "outside_preview" and case in ranked and case not in sample}
    plans, checkable = {}, {}
    for domain in sorted(CORPORA):
        archive, cases = domain_config(args.dataset_dir, domain)
        resolver = ReviewSources(archive)
        possible = diagnostic & cases.keys()
        tasks = {case: (domain, {"question": item.query.partition(": ")[2], "answer": item.answer})
                 for case, item in cases.items() if case in possible}
        reference = literal_evidence(archive, possible, tasks)
        for case in sorted((set(sample) | possible) & cases.keys()):
            row = baseline[case]
            prefix = row["evidence"]
            assert measure(prefix) == row["reader_tokens"]
            visible = {item["node"] for item in resolver.packets(prefix)} | set(row["opened"])
            ids = ranked[case]
            assert len(set(ids)) == len(ids) == 240
            if case in possible:
                phrases = reference[case]
                wanted = set().union(*phrases.values())
                if not wanted.intersection(ids):
                    continue
            windows = window_sources(archive, (node for node in ids if node not in visible), measure)
            flat = [rendered for window in windows for _, _, rendered in window]
            if case in possible:
                assert not contains(prefix, reference[case])
                if not contains(flat, reference[case]):
                    continue
                checkable[case] = reference[case]
            plans[case] = {"windows": [[node for node, _, _ in group] for group in windows],
                           "wide_tokens": measure(flat)}
        print(f"{domain}: {len(plans)} total sealed window banks.", flush=True)
    diagnostic_cases = sorted(checkable)
    rng.shuffle(diagnostic_cases)
    diagnostic_cases = diagnostic_cases[:DIAGNOSTIC_MAX]
    roster = [*sample, *diagnostic_cases]
    rng.shuffle(roster)
    assert len(set(roster)) == len(roster)
    write(args.output / "banks.json", {case: plans[case] for case in roster})
    write(args.output / "roster.json", {"cases": roster, "sample": sample, "diagnostic": diagnostic_cases,
                                       "stage_sha256": sha(stage_path), "baseline_sha256": sha(baseline_file)})
    print(f"Sealed {len(sample)} random cases and {len(diagnostic_cases)} evidence-present diagnostic cases.", flush=True)


def evaluate(args, baseline, measure):
    import paired as engine

    roster = read(args.output / "roster.json")
    bank = read(args.output / "banks.json")
    assert bank.keys() == set(roster["cases"])
    tasks, windows = {}, {}
    for domain in sorted(CORPORA):
        archive, cases = domain_config(args.dataset_dir, domain)
        for case in bank.keys() & cases.keys():
            item = cases[case]
            tasks[case] = {"question": item.query.partition(": ")[2], "asking_user_id": item.asker,
                           "answer": item.answer}
            index = archive.transcript
            windows[case] = [[(node, index.by_node[node].text, archive.render(index.by_node[node]))
                              for node in group] for group in bank[case]["windows"]]
            assert measure([text for group in windows[case] for _, _, text in group]) == bank[case]["wide_tokens"]
    assert tasks.keys() == windows.keys() == bank.keys()
    ledger = args.assets / "groupmem-scoped-reader-frontloaded-20261210/paired/audit.json"
    prior = Decimal(read(ledger)["cumulative_upper_cny"])
    assert prior + RUN_CAP <= PROJECT_CAP
    provider = engine.load("window_reader_provider", args.assets / "groupmem-v4-flash-0731-20261203/run.py")
    provider.CAP, provider.peak = int(RUN_CAP * engine.UNITS), lambda now: True
    grader = engine.load("window_reader_judge", args.assets / "groupmem-update-trails-20261204/paid.py")
    prompts, parser = grader.prompts_and_parser()
    official = engine.load("window_reader_hash", args.assets / "groupmem-preview-full-812b83c-20261205/run.py")
    source = read(args.assets / "groupmem-minilm-full-20261210/full/protocol.json")
    assert provider.MODEL == source["model"] and official.digest(prompts) == source["prompts_sha256"]
    protocol = {**roster, "model": provider.MODEL, "prior_cny": str(prior), "cap": str(RUN_CAP),
                "project_cap": str(PROJECT_CAP), "arms": ARMS, "map_prompt_sha256": digest(MAP_PROMPT),
                "banks_sha256": sha(args.output / "banks.json"), "ledger_sha256": sha(ledger),
                "prompts_sha256": source["prompts_sha256"], "source_commit": source["source_commit"],
                "window_source": "canonical original bodies from pinned contextual-hybrid bank"}
    engine.OUT, engine.ARM, engine.CAP, engine.TOTAL = args.output / "paired", ARMS, RUN_CAP, PROJECT_CAP
    engine.OUT.mkdir(exist_ok=True)
    write(engine.OUT / "protocol.json", protocol)
    original = engine.evaluate

    def compare(case, prompts, parser, item, base, case_windows, call):
        context = base["evidence"]
        before = measure(context)
        findings = []
        for index, group in enumerate(case_windows):
            evidence = "\n\n".join(rendered for _, _, rendered in group)
            request = f"Source messages:\n{evidence}\n\nAsking user: {item['asking_user_id']}\nQuestion: {item['question']}"
            result, end = call(case, f"map_{index}", MAP_PROMPT, request, False, 1024)
            extracted = parse_findings(result, group)
            if extracted is None or end == "length":
                result, end = call(case, f"map_{index}_retry", MAP_PROMPT,
                                   request + "\nReturn the JSON object only.", False, 1536)
                extracted = parse_findings(result, group)
            if extracted is None or end == "length":
                extracted = []
            findings.append(extracted)
        raw = [text for group in case_windows for _, _, text in group]
        wide = [*context, *raw]
        compact = compact_context(context, case_windows, findings, measure)
        outcomes = original(case, prompts, parser, item, base, {
            "ordinary": {"context": context, "new_nodes": [], "extra_tokens": 0},
            "wide": {"context": wide, "new_nodes": [node for group in case_windows for node, _, _ in group],
                     "extra_tokens": measure(wide) - before},
            "windowed": compact,
        }, call)
        outcomes["findings"] = [[list(pair) for pair in group] for group in findings]
        outcomes["windowed_sources"] = compact["new_nodes"]
        return outcomes

    engine.evaluate = compare
    frame = provider, prompts, parser, tasks, baseline, windows, protocol
    if args.mode == "live" and not engine.live(frame, args.key_file, 6, len(tasks)):
        engine.audit(frame)
        return 2
    if not engine.audit(frame):
        return 1

    from measure import literal_evidence, pair_metrics

    rows = {row["case"]: row for row in engine.load_stream(engine.OUT / "pairs.jsonl")}
    audit = read(engine.OUT / "audit.json")
    assert audit["response_replay"] == audit["saved_receipts"] and rows.keys() == set(roster["cases"])
    report = {}
    for label in ("sample", "diagnostic"):
        selected = [rows[case] for case in roster[label]]
        scores = {arm: [row["arms"][arm]["correct"] for row in selected] for arm in ARMS}
        report[label] = {"n": len(selected), "scores": {arm: sum(flags) for arm, flags in scores.items()},
                         "windowed_vs_wide": pair_metrics(list(zip(scores["wide"], scores["windowed"], strict=True))),
                         "windowed_vs_ordinary": pair_metrics(list(zip(scores["ordinary"], scores["windowed"], strict=True))),
                         "wide_vs_ordinary": pair_metrics(list(zip(scores["ordinary"], scores["wide"], strict=True)))}
    coverage = {}
    for domain in sorted(CORPORA):
        relevant = {case for case in roster["diagnostic"] if case.startswith(domain.lower() + "/")}
        if not relevant:
            continue
        archive, _ = domain_config(args.dataset_dir, domain)
        questions = {case: (domain, tasks[case]) for case in relevant}
        refs = literal_evidence(archive, relevant, questions)
        for case, phrases in refs.items():
            nodes = set().union(*phrases.values())
            assert nodes.intersection(node for group in bank[case]["windows"] for node in group)
            coverage[case] = bool(nodes.intersection(rows[case]["windowed_sources"]))
    report["diagnostic"]["retained_literal_cases"] = sum(coverage.values())
    write(args.output / "comparison.json", report)
    return 0


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("mode", choices=("prepare", "live", "audit"))
    cli.add_argument("--assets", type=Path, required=True)
    cli.add_argument("--dataset-dir", type=Path, required=True)
    cli.add_argument("--output", type=Path, required=True)
    cli.add_argument("--key-file", type=Path)
    args = cli.parse_args()
    if args.mode == "live" and args.key_file is None:
        cli.error("live mode requires --key-file")
    args.output.mkdir(parents=True, exist_ok=True)
    for helper in ("groupmem-selection-fusion-20261208", "groupmem-scoped-followup-20261208"):
        sys.path.insert(0, str(args.assets.resolve() / helper))
    baseline, baseline_file = base(args.assets)
    measure = tokenizer(args.assets)
    with (args.output / ".lock").open("a") as guard:
        fcntl.flock(guard, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if args.mode == "prepare":
            prepare(args, baseline, baseline_file, measure)
        else:
            return evaluate(args, baseline, measure)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
