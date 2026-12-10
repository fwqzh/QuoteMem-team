"""Check query-local decision cards offline and compare fresh reads on fixed evidence."""

import argparse
from collections import Counter, defaultdict
from decimal import Decimal
import fcntl
import json
from pathlib import Path
from random import Random
import sys

from examples.groupmem import CORPORA
from examples.groupmem_depth_selection_trial import baseline_from
from examples.groupmem_phrase_paths_trial import freeze, read, sha, tasks_for, transcript
from examples.groupmem_relation_index_trial import counter
from examples.groupmem_scoped_reader import CAP, ScopedReader
from quotemem_team.store import digest


RUN_CAP = Decimal("1.45")
PROJECT_CAP = Decimal("650")
ARMS = ("ordinary", "frontloaded_cards")
SEED = 12101007
SAMPLE = 12


def fixed_evidence(assets, baseline):
    source = assets / "groupmem-evidence-budget-20261210"
    amendments = {}
    for location, fingerprint in read(source / "semantic-decks.json").items():
        path = Path(location)
        assert sha(path) == fingerprint
        amendments.update(read(path))
    combined = {case: [*row["evidence"], *amendments.get(case, {}).get("semantic", {}).get("extras", ())]
                for case, row in baseline.items()}
    diagnostic = source / "semantic-matches.json"
    return combined, set(read(diagnostic)["cases"]), source


def prepare(assets, output, base, evidence, diagnostic):
    count = counter(assets)
    fingerprints = {}
    selected = {}
    for domain in sorted(CORPORA):
        archive = transcript(domain)
        reader = ScopedReader(archive)
        results = {}
        tasks = tasks_for(domain)
        for case, (_, item) in sorted(tasks.items()):
            focused = reader.focus(item["question"], item["asking_user_id"], evidence[case], count)
            results[case] = focused
            if focused:
                selected[case] = base[case]["category"]
        path = output / f"{domain.lower()}-cards.json"
        freeze(path, results)
        fingerprints[path.name] = sha(path)
        print(f"Sealed {len(results)} {domain} cases and {sum(bool(x) for x in results.values())} focused packets.",
              flush=True)
    freeze(output / "cards.json", fingerprints)

    recent = assets / "groupmem-evidence-budget-20261210/semantic-answer-comparison.json"
    sem_proto = recent.parent / "semantic-protocol.json"
    exclusions = set(read(sem_proto)["diagnostic_cases"]) | set(read(sem_proto)["sampled_cases"])
    reserve = assets / "groupmem-candidate-choice-20261206/fresh/frozen-cohort.json"
    exclusions.update(read(reserve)["cases"])
    pool = sorted(selected.keys() - exclusions - diagnostic)
    random = Random(SEED)
    sampled = random.sample(pool, SAMPLE)
    chosen_diagnostic = sorted(diagnostic & selected.keys())
    roster = [*sampled, *chosen_diagnostic]
    random.shuffle(roster)
    freeze(output / "roster.json", {"cases": roster, "sample": sampled, "diagnostic": chosen_diagnostic,
                                  "all_diagnostic_cases": sorted(diagnostic),
                                  "randomized_scope": "random among activated held-out routes",
                                  "candidate_policy": "same displayed originals, bounded single discussion, explicit wording labels",
                                  "focus_cap": CAP, "seed": SEED})


def read_armed(output):
    combined = {}
    for filename, fingerprint in read(output / "cards.json").items():
        path = output / filename
        assert sha(path) == fingerprint
        combined.update(read(path))
    return combined


def check(assets, output, baseline, evidence, diagnostic):
    from measure import contains, literal_evidence

    count = counter(assets)
    packets = read_armed(output)
    roster = read(output / "roster.json")
    assert packets.keys() == baseline.keys()
    summary = defaultdict(Counter)
    for domain in sorted(CORPORA):
        source = transcript(domain)
        resolver = ScopedReader(source)
        tasks = tasks_for(domain)
        eligible = {case for case in tasks if packets[case] or case in diagnostic}
        refs = literal_evidence(source, eligible, tasks)
        for case in tasks:
            full = evidence[case]
            card = packets[case]
            groups = ["all", baseline[case]["category"]]
            if case in roster["sample"]:
                groups.append("sample")
            if case in diagnostic:
                groups.append("diagnostic")
            for name in groups:
                summary[name]["n"] += 1
            if not card:
                continue
            visible = resolver.displayed(full)
            shown = []
            labels = " / ".join(dict.fromkeys(value for value in card["scope"][1:3] if value))
            for line in card["cards"]:
                original, _, _ = line.rpartition("\nSource wording: ")
                span_text = original.removesuffix(f"\nDiscussion: {labels}") if labels else original
                exact, = resolver.displayed([span_text])
                assert list(source.membership[exact.message.node]) == card["scope"]
                assert any(raw.message.node == exact.message.node and raw.start <= exact.start and exact.end <= raw.end
                           for raw in visible)
                shown.append(exact.quote)
            assert count(card["cards"]) == card["support_tokens"] <= CAP
            phrase = refs[case]
            had_phrase = bool(phrase) and contains([span.quote for span in visible], phrase)
            kept = had_phrase and contains(shown, phrase)
            for name in groups:
                stats = summary[name]
                stats["activated"] += 1
                stats["ordinary_tokens"] += count(full)
                stats["focused_tokens"] += card["support_tokens"]
                stats["reference_visible"] += had_phrase
                stats["reference_kept"] += kept
                stats["from_explicitly_named_scope"] += card["named_scope"]
    freeze(output / "offline-audit.json", summary)
    print(json.dumps({k: summary[k] for k in ("all", "sample", "diagnostic", "knowledge_update")}, indent=2), flush=True)


def live(assets, output, baseline, evidence, keyfile, workers):
    import paired as engine

    offline = read(output / "offline-audit.json")
    assert offline["diagnostic"]["reference_kept"] >= 2
    protocol = read(output / "roster.json")
    roster = protocol["cases"]
    cards = read_armed(output)
    tasks = {case: item for domain in CORPORA for case, (_, item) in tasks_for(domain).items() if case in roster}
    assert set(roster) == tasks.keys()
    packets = {}
    count = counter(assets)
    for case in roster:
        ordinary = evidence[case]
        focus = ["Discussion excerpts relevant to the question. Each quote comes from the full evidence below.",
                 *cards[case]["cards"]]
        frontloaded = [*focus, *ordinary]
        packets[case] = {
            "ordinary": {"context": ordinary, "new_nodes": [], "extra_tokens": 0},
            "frontloaded_cards": {"context": frontloaded, "new_nodes": [],
                                  "extra_tokens": count(frontloaded) - count(ordinary)},
        }
    ledger = assets / "groupmem-evidence-budget-20261210/semantic-paid/audit.json"
    prior = Decimal(read(ledger)["cumulative_upper_cny"])
    assert prior + RUN_CAP <= PROJECT_CAP
    provider = engine.load("scope_cards_provider", assets / "groupmem-v4-flash-0731-20261203/run.py")
    provider.CAP = int(RUN_CAP * engine.UNITS)
    provider.peak = lambda now: True
    grader = engine.load("scope_cards_grader", assets / "groupmem-update-trails-20261204/paid.py")
    prompts, parser = grader.prompts_and_parser()
    assert provider.MODEL == "deepseek-v4-flash-0731"
    old = engine.load("scope_cards_hash", assets / "groupmem-preview-full-812b83c-20261205/run.py")
    assert old.digest(prompts) == read(assets / "groupmem-minilm-full-20261210/full/protocol.json")["prompts_sha256"]
    output_protocol = {**protocol, "model": provider.MODEL, "prior_cny": str(prior), "cap": str(RUN_CAP),
                       "paired_policy": "add focused cards before the entire ordinary context",
                       "packets_sha256": digest(packets), "ledger_sha256": sha(ledger),
                       "cards_sha256": sha(output / "cards.json")}
    engine.ARM, engine.OUT, engine.CAP, engine.TOTAL = ARMS, output / "paired", RUN_CAP, PROJECT_CAP
    engine.OUT.mkdir(exist_ok=True)
    engine.freeze(engine.OUT / "protocol.json", output_protocol)
    framed = provider, prompts, parser, tasks, baseline, packets, output_protocol
    if keyfile is not None and not engine.live(framed, keyfile, workers, len(roster)):
        return 2
    assert engine.audit(framed)

    from measure import pair_metrics

    rows = {row["case"]: row for row in engine.load_stream(engine.OUT / "pairs.jsonl")}
    assert rows.keys() == set(roster)
    comparison = {}
    for name in ("sample", "diagnostic"):
        flags = [tuple(rows[case]["arms"][arm]["correct"] for arm in ARMS) for case in protocol[name]]
        comparison[name] = {"n": len(flags), "ordinary": sum(a for a, _ in flags),
                            "frontloaded_cards": sum(b for _, b in flags), **pair_metrics(flags)}
    freeze(output / "comparison.json", comparison)
    print(json.dumps(comparison, indent=2), flush=True)
    return 0


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("mode", choices=("prepare", "check", "live", "audit"))
    cli.add_argument("--assets", type=Path, required=True)
    cli.add_argument("--output", type=Path, required=True)
    cli.add_argument("--key-file", type=Path)
    cli.add_argument("--workers", type=int, default=10, choices=range(1, 25))
    args = cli.parse_args()
    if args.mode == "live" and not args.key_file:
        cli.error("live mode requires --key-file")
    assets, output = args.assets.resolve(), args.output.resolve()
    sys.path.insert(0, str(assets / "groupmem-selection-fusion-20261208"))
    sys.path.insert(0, str(assets / "groupmem-scoped-followup-20261208"))
    base = baseline_from(assets)
    evidence, diagnostics, earlier = fixed_evidence(assets, base)
    output.mkdir(parents=True, exist_ok=True)
    with (output / ".lock").open("a") as guard:
        fcntl.flock(guard, fcntl.LOCK_EX | fcntl.LOCK_NB)
        freeze(output / "inputs.json", {
            str(path): sha(path) for path in (Path(__file__), Path("examples/groupmem_scoped_reader.py"),
                                            earlier / "semantic-decks.json", earlier / "semantic-matches.json")})
        if args.mode == "prepare":
            prepare(assets, output, base, evidence, diagnostics)
        elif args.mode == "check":
            check(assets, output, base, evidence, diagnostics)
        else:
            return live(assets, output, base, evidence, args.key_file if args.mode == "live" else None, args.workers)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
