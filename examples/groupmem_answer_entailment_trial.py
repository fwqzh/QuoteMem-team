"""Replay a local evidence verifier over archived DeepSeek answers without a model API."""

import argparse
from collections import Counter
from difflib import SequenceMatcher
import json
from pathlib import Path
import sys
from time import perf_counter

from examples.groupmem import CORPORA
from examples.groupmem_answer_entailment import (
    Entailment, MIN_LEAD, MIN_SUPPORT, aggregate, answer_claims, answer_key, choose, claim_witnesses, excerpts,
    preserves_date_precision, values, witness_matches,
)
from examples.groupmem_bge_segments import render_selection
from examples.groupmem_claim_review import ReviewSources
from examples.groupmem_evidence_routes_trial import base, domain_config, read, sha, write


REVISION = "6bc2a55c7c0f7e2bc68de60bb248e523e2612abb"
MODEL_SHA = {
    "model_int8.onnx": "fda286f22872be2ac08f2d08d18465fb39a630aef496ca1c148da804a1f26f0e",
    "config.json": "95300a238aaea78dfa0b100a3b53bf8bc233da8e7f3da54dc077135340d76b4f",
    "tokenizer.json": "a86f883318afa11c8c10466f1bf4efaeb6ded28a52cbe57217a8fa0d0a2a87df",
}
ARMS = ("historical_best", "ordinary", "linked_event", "december_8")
PORTFOLIO = "groupmem-event-linked-full-20261210"
CONTEXTS = "groupmem-event-linked-qualification-20261210"
OLDER = "groupmem-main-52e2c3d-full-20261208"


def archives(assets):
    best, source = base(assets)
    pins = {"primary": sha(source)}
    histories = {}
    for folder, field in ((PORTFOLIO, "sha256"), (OLDER, "file_hashes")):
        root = assets / folder
        path = root / "pairs.jsonl"
        assert sha(path) == read(root / "audit.json")[field][path.name]
        pins[folder] = sha(path)
        rows = {row["case"]: row for row in map(json.loads, path.read_text().splitlines())}
        assert rows.keys() == best.keys()
        histories[folder] = rows
    return best, histories[PORTFOLIO], histories[OLDER], pins


def packet(assets, pins):
    root = assets / CONTEXTS
    path = root / "packets.json"
    proof = read(root / "seal.json")
    assert proof["baseline"] == pins["primary"] and proof["packets"] == sha(path)
    return read(path), proof


def candidate_texts(old, newer, earlier):
    arms = {"historical_best": old["answer"]}
    arms.update({name: item["answer"] for name, item in newer["arms"].items()})
    arms["december_8"] = earlier["answer"]
    assert arms.keys() == set(ARMS)
    return {name: arms[name] for name in ARMS}


def rank(args):
    old, recent, earlier, pins = archives(args.assets)
    packets, proof = packet(args.assets, pins)
    model = args.output / "model"
    assert {name: sha(model / name) for name in MODEL_SHA} == MODEL_SHA
    engine = Entailment(model)
    version = {"model": "Xenova/nli-deberta-v3-small", "revision": REVISION, "hashes": MODEL_SHA,
               "answers": pins, "qualification": proof, "domains": args.domains,
               "method": "Common visible evidence; lexical question relevance followed by local entailment.",
               "minimum_support": MIN_SUPPORT, "minimum_lead": MIN_LEAD}
    suffix = "" if set(args.domains) == CORPORA.keys() else "-" + "-".join(sorted(args.domains)).lower()
    write(args.output / f"protocol{suffix}.json", version)
    for domain in args.domains:
        destination = args.output / f"{domain.lower()}-choices.json"
        seal = args.output / f"{domain.lower()}-seal.json"
        if destination.exists() and seal.exists():
            sealed = read(seal)
            assert set(sealed["answers"]) == set(pins) and sealed["answers"] == pins
            assert sealed["choices"] == sha(destination) and sealed["model"] == MODEL_SHA
            continue
        started = perf_counter()
        archive, questions = domain_config(args.dataset_dir, domain)
        resolver = ReviewSources(archive)
        inputs, plans = [], {}
        for key, case in questions.items():
            question = case.query.partition(": ")[2]
            texts = candidate_texts(old[key], recent[key], earlier[key])
            primary = texts[ARMS[0]]
            aliases = {answer_key(primary)}
            unique = {ARMS[0]: answer_claims(question, primary)}
            for name in ARMS[1:]:
                value = answer_key(texts[name])
                if value not in aliases:
                    aliases.add(value)
                    unique[name] = answer_claims(question, texts[name])
            plans[key] = {name: [] for name in unique}
            if not unique[ARMS[0]] or sum(bool(value) for value in unique.values()) < 2:
                continue
            primary_context = old[key]["evidence"]
            supplement = packets[key]["linked_event"]["selected"]
            assert len(supplement) == recent[key]["arms"]["linked_event"]["new_sources"]
            context = [*primary_context, *earlier[key]["evidence"],
                       *(render_selection(archive, item["node"])[0] for item in supplement)]
            visible = excerpts(resolver.packets(context))
            for name, claims in unique.items():
                for claim in claims:
                    start = len(inputs)
                    witnesses = claim_witnesses(question, claim, visible, archive.transcript.term_weights)
                    inputs.extend((source.text, claim) for source in witnesses)
                    plans[key][name].append((start, len(inputs), [source.node for source in witnesses]))
        print(domain, len(questions), "questions,", len(inputs), "entailment pairs", flush=True)
        memberships = engine.score(inputs)
        selections = {}
        for key, candidates in plans.items():
            values = {name: aggregate([memberships[start:end] for start, end, _ in parts])
                      for name, parts in candidates.items()}
            choice = choose(values, ARMS[0])
            selections[key] = {"choice": choice, "scores": values,
                               "witnesses": {name: [ids for _, _, ids in ranges] for name, ranges in candidates.items()}}
        write(destination, selections)
        write(seal, {"answers": pins, "choices": sha(destination), "model": MODEL_SHA, "pairs": len(inputs)})
        print(domain, len(selections), "sealed after", round(perf_counter() - started, 1), "seconds", flush=True)


def audit(args):
    from measure import pair_metrics

    old, recent, earlier, pins = archives(args.assets)
    outcomes, groups = {}, {}
    for domain in args.domains:
        name = domain.lower()
        path = args.output / f"{name}-choices.json"
        sealed = read(args.output / f"{name}-seal.json")
        assert sealed["choices"] == sha(path) and sealed["answers"] == pins and sealed["model"] == MODEL_SHA
        choices = read(path)
        assert choices.keys() == {key for key in old if key.startswith(name + "/")}
        for key, selection in choices.items():
            scores = {ARMS[0]: old[key]["correct"], "december_8": earlier[key]["correct"]}
            scores.update({arm: value["correct"] for arm, value in recent[key]["arms"].items()})
            selected = selection["choice"]
            score = bool(scores[selected])
            labels = ["all", name, old[key]["category"]]
            if recent[key]["arms"]["ordinary"]["correct"] != recent[key]["arms"]["linked_event"]["correct"]:
                labels.append("matched_flip")
            row = outcomes[key] = {"choice": selected, "correct": score,
                                   "best_correct": old[key]["correct"], "oracle": any(scores.values())}
            for group in labels:
                groups.setdefault(group, []).append(row)
    summary = {group: {"cases": len(items), "selected_correct": sum(item["correct"] for item in items),
                       "best_correct": sum(item["best_correct"] for item in items),
                       "oracle": sum(item["oracle"] for item in items),
                       "choices": dict(Counter(item["choice"] for item in items)),
                       "paired": pair_metrics([(item["best_correct"], item["correct"]) for item in items])}
               for group, items in groups.items()}
    suffix = "" if set(args.domains) == CORPORA.keys() else "-" + "-".join(sorted(args.domains)).lower()
    write(args.output / f"audit{suffix}.json", {"groups": summary, "outcomes": outcomes,
                                               "source_archives": pins, "api_calls": 0})
    print(json.dumps(summary["all"], indent=2), flush=True)


def diagnose(args):
    """Inspect verdict changes and the union of available archived answers."""
    old, recent, earlier, pins = archives(args.assets)
    model = args.output / "model"
    assert {name: sha(model / name) for name in MODEL_SHA} == MODEL_SHA
    cases = sorted(key for key, value in recent.items()
                   if value["arms"]["ordinary"]["correct"] != value["arms"]["linked_event"]["correct"])
    pairs = [(recent[key]["arms"]["ordinary"]["answer"], recent[key]["arms"]["linked_event"]["answer"])
             for key in cases]
    probabilities = Entailment(model).score([order for pair in pairs for order in (pair, pair[::-1])])
    details = {}
    for offset, (key, (ordinary, linked)) in enumerate(zip(cases, pairs, strict=True)):
        entailment = [scores[1] for scores in probabilities[2*offset:2*offset+2]]
        details[key] = {
            "verdict_change": "rescued" if recent[key]["arms"]["linked_event"]["correct"] else "regressed",
            "lengths": [len(ordinary.split()), len(linked.split())],
            "wording_ratio": round(SequenceMatcher(a=answer_key(ordinary), b=answer_key(linked),
                                                   autojunk=False).ratio(), 4),
            "mutual_entailment": entailment,
            "high_mutual_entailment": min(entailment) >= 0.9,
        }
    available = Counter()
    for key, primary in old.items():
        flags = [primary["correct"], earlier[key]["correct"], *(row["correct"] for row in recent[key]["arms"].values())]
        available.update(any_correct=any(flags), candidates_correct=sum(flags),
                         primary_wrong_alt_correct=not flags[0] and any(flags[1:]))
    write(args.output / "change-diagnostic.json", {"cases": details, "archive": pins, "pool": dict(available),
                                                   "model_api_calls": 0, "threshold": 0.9})
    print(len(cases), "verdict changes,", sum(item["high_mutual_entailment"] for item in details.values()),
          "flagged by the local equivalence heuristic;", available["any_correct"], "oracle answers.", flush=True)


def historical_answers(assets, current, december):
    """Load and verify additional audited DeepSeek outputs."""
    consensus = assets / "groupmem-consensus-20261210"
    protocol = read(consensus / "protocol.json")
    archived = assets / "groupmem-independent-candidate-evidence-20261209/run.py"
    assert sha(archived) == protocol["archived_reader"]
    for name, fingerprint in protocol["input_archives"].items():
        path = Path(name)
        local = assets / path.relative_to("bench-results") if not path.is_absolute() else path
        assert sha(local) == fingerprint
    rewritten = assets / "groupmem-best-full-20261210/pairs.jsonl"
    assert sha(rewritten) == protocol["extra_reader"]
    other = {row["case"]: row for row in map(json.loads, rewritten.read_text().splitlines())}
    def prior_rows(name):
        return list(map(json.loads, (assets / name).read_text().splitlines()))

    records = {
        "selective": {row["case"]: row for row in prior_rows("groupmem-preview-full-812b83c-20261205/pairs.jsonl")},
        "channel": {f"{row['domain']}/{row['id']}": row
                    for row in prior_rows("groupmem-main-35edb6f-full-20261205/results.jsonl")},
        "first": {f"{row['domain']}/{row['id']}": row
                  for row in prior_rows("groupmem-v4-flash-0731-20261203/results.jsonl")},
    }
    joined = {f"{row['domain']}/{row['id']}": row["arms"]
              for row in prior_rows("groupmem-full-source-pairs-20261204/pairs.jsonl")}
    assert current.keys() == other.keys() == joined.keys()
    assert all(history.keys() == current.keys() for history in records.values())
    historical = {case: [december[case], other[case], *(history[case] for history in records.values()),
                         joined[case]["enhanced"], joined[case]["original"]] for case in current}
    assert sum(any(item["correct"] for item in values) for values in historical.values()) == 592
    return historical, sha(consensus / "protocol.json")


def coverage(args):
    """Bound the answer pool under optimistic and consistent historical verdicts."""
    current, recent, december, pins = archives(args.assets)
    historical, protocol = historical_answers(args.assets, current, december)
    counts, cases = {}, {}
    for key in sorted(current):
        baseline = current[key]
        choices = [*historical[key], baseline, *recent[key]["arms"].values()]
        judgments = {}
        for item in choices:
            text = answer_key(item["answer"])
            if text:
                judgments.setdefault(text, set()).add(bool(item["correct"]))
        optimistic = any(True in grades for grades in judgments.values())
        consistent = any(grades == {True} for grades in judgments.values())
        conflict = any(len(grades) > 1 for grades in judgments.values())
        cases[key] = {"optimistic": optimistic, "consistent": consistent, "conflict": conflict,
                      "historical_best": bool(baseline["correct"])}
        for label in ("all", baseline["category"]):
            counts.setdefault(label, Counter()).update(
                cases=1, historical_best=bool(baseline["correct"]), optimistic=optimistic,
                consistent=consistent, repeated_answer_conflict=conflict,
                optimistic_new=optimistic and not baseline["correct"],
                consistent_new=consistent and not baseline["correct"],
            )
    write(args.output / "archived-coverage.json", {"groups": counts, "cases": cases, "api_calls": 0,
                                                   "current_inputs": pins,
                                                   "historical_protocol": protocol})
    print(dict(counts["all"]), flush=True)


def challenge(args):
    """Check whether nearby but distinct task details can satisfy the verifier."""
    model = args.output / "model"
    assert {name: sha(model / name) for name in MODEL_SHA} == MODEL_SHA
    contexts = (
        ("canary rollout", "dashboard change"),
        ("retention review", "access review"),
        ("approval checklist", "policy checklist"),
        ("backup handoff", "incident handoff"),
        ("QA signoff gate", "operations signoff gate"),
        ("migration window", "replay window"),
    )
    tasks = []
    for primary, adjacent in contexts:
        tasks.extend((
            ("date", f"The {primary} deadline is 2025-08-07. The {adjacent} deadline is 2025-08-08.",
             f"The {primary} deadline is 2025-08-07.", f"The {primary} deadline is 2025-08-08."),
            ("owner", f"Alex owns the {primary}. Morgan owns the {adjacent}.",
             f"Alex owns the {primary}.", f"Morgan owns the {primary}."),
            ("approval", f"QA proposed the {primary}, but approval is pending. QA approved the {adjacent}.",
             f"Approval for the {primary} is pending.", f"QA approved the {primary}."),
            ("scope", f"Ops withdrew the {primary} and kept the {adjacent} active.",
             f"Ops withdrew the {primary}.", f"Ops kept the {primary} active."),
        ))
    scores = Entailment(model).score([(premise, claim) for _, premise, pos, neg in tasks for claim in (pos, neg)])
    reports = {}
    for index, (group, *_) in enumerate(tasks):
        positive, negative = scores[2*index:2*index+2]
        stats = reports.setdefault(group, Counter())
        stats.update(cases=1, positive_preferred=positive[1] > negative[1],
                     wrong_strong_support=negative[1] - negative[0] >= MIN_SUPPORT)
    write(args.output / "scope-challenge.json", {"groups": reports, "examples": tasks,
                                                  "scores": scores, "model": MODEL_SHA, "api_calls": 0})
    print({group: dict(data) for group, data in reports.items()}, flush=True)


def value_guard(args):
    """Require explicit answer values to be present in a supporting source."""
    from measure import pair_metrics

    old, recent, earlier, pins = archives(args.assets)
    qualified, proof = packet(args.assets, pins)
    model = args.output / "model"
    assert {name: sha(model / name) for name in MODEL_SHA} == MODEL_SHA
    engine = Entailment(model)
    decisions, inputs = {}, {}
    for domain in args.domains:
        path = args.output / f"{domain.lower()}-choices.json"
        seal = read(args.output / f"{domain.lower()}-seal.json")
        inputs[domain] = sha(path)
        assert seal["choices"] == inputs[domain] and seal["answers"] == pins
        choices = read(path)
        archive, questions = domain_config(args.dataset_dir, domain)
        resolver = ReviewSources(archive)
        for key, case in questions.items():
            picked = choices[key]["choice"]
            question = case.query.partition(": ")[2]
            if picked == ARMS[0]:
                decisions[key] = picked
                continue
            answers = candidate_texts(old[key], recent[key], earlier[key])
            if not preserves_date_precision(question, answers[ARMS[0]], answers[picked]):
                decisions[key] = ARMS[0]
                continue
            claims = [claim for claim in answer_claims(question, answers[picked]) if any(values(claim))]
            if not claims:
                decisions[key] = picked
                continue
            records = [*old[key]["evidence"], *earlier[key]["evidence"],
                       *(render_selection(archive, entry["node"])[0]
                         for entry in qualified[key]["linked_event"]["selected"])]
            displayed = excerpts(resolver.packets(records))
            passed = True
            for claim in claims:
                witnesses = claim_witnesses(question, claim, displayed, archive.transcript.term_weights)
                eligible = [source for source in witnesses if witness_matches(
                    claim, source.text, archive.transcript.by_node[source.node].timestamp
                )]
                scores = engine.score([(source.text, claim) for source in eligible])
                if not any(entailed - contradicted >= MIN_SUPPORT for contradicted, entailed in scores):
                    passed = False
                    break
            decisions[key] = picked if passed else ARMS[0]
    suffix = "" if set(args.domains) == CORPORA.keys() else "-" + "-".join(sorted(args.domains)).lower()
    path = args.output / f"guarded-choices{suffix}.json"
    write(path, {"choices": decisions, "sources": inputs, "qualification": proof})
    rows = []
    for key, arm in decisions.items():
        baseline = old[key]["correct"]
        archived_scores = {name: result["correct"] for name, result in recent[key]["arms"].items()}
        archived_scores[ARMS[0]] = baseline
        archived_scores["december_8"] = earlier[key]["correct"]
        rows.append((baseline, archived_scores[arm]))
    stats = {"cases": len(rows), "correct": sum(score for _, score in rows), "baseline": sum(baseline for baseline, _ in rows),
             "paired": pair_metrics(rows), "switches": sum(arm != ARMS[0] for arm in decisions.values()),
             "guarded_choices": sha(path), "api_calls": 0}
    write(args.output / f"guarded-audit{suffix}.json", stats)
    print(stats, flush=True)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("mode", choices=("rank", "audit", "diagnose", "coverage", "challenge", "value-guard"))
    for name in ("assets", "dataset-dir", "output"):
        cli.add_argument(f"--{name}", type=Path, required=True)
    cli.add_argument("--domains", nargs="+", choices=CORPORA, default=list(CORPORA))
    args = cli.parse_args()
    if args.mode == "rank":
        rank(args)
    elif args.mode == "diagnose":
        diagnose(args)
    elif args.mode == "coverage":
        coverage(args)
    elif args.mode == "challenge":
        challenge(args)
    else:
        sys.path.insert(0, str(args.assets / "groupmem-selection-fusion-20261208"))
        if args.mode == "value-guard":
            value_guard(args)
        else:
            audit(args)


if __name__ == "__main__":
    main()
