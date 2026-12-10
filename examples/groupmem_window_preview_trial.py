"""Rerank deeper candidates and verify which exact original excerpts reach the selector."""

import argparse
from collections import Counter, defaultdict
import json
from math import isfinite
from pathlib import Path
from random import Random
import sys

from examples.groupmem import CORPORA, questions
from examples.groupmem_bridges import SEARCH_NOISE
from examples.groupmem_contrastive_previews_trial import (
    KEEP, LIMIT, MISS_AUDIT, PREVIEWS, original_preview, pack, preview_meter,
)
from examples.groupmem_evidence_routes_trial import domain_config, read, sha, write
from examples.groupmem_reader_coverage_trial import minilm
from examples.groupmem_source_spans import spans
from quotemem_team.search import terms


BANK = "groupmem-contrastive-previews-20261210"
SEED = 2026121095
CONTROL = "groupmem-candidate-choice-20261206/fresh/frozen-cohort.json"
ARMS = ("hybrid", "minilm_full", "minilm_spans", "minilm_spans_visible")
MAX_SPANS = 2


def cohort(args):
    source = args.assets / MISS_AUDIT
    diagnostic = {key for key, row in read(source)["cases"].items()
                  if row["failure_location"] == "matching_original_outside_preview_deck"}
    assert len(diagnostic) == 54
    hold = set(read(args.assets / CONTROL)["cases"])
    by_category = defaultdict(list)
    for domain in CORPORA:
        for case in questions(args.dataset_dir, domain, 0):
            key = f"{domain.lower()}/{case.case_id}"
            if key not in diagnostic and key not in hold:
                by_category[case.category].append(key)
    rng = Random(SEED)
    blind = {key for name in sorted(by_category) for key in rng.sample(sorted(by_category[name]), 8)}
    return diagnostic, blind


def preview_score(engine, archive, question, nodes):
    """Score the same candidates as full messages and as two bounded source spans."""
    index = archive.transcript
    query = terms(question) - SEARCH_NOISE
    weighted = {word: index.term_weights.get(word, 0.0) for word in query}
    whole, windows = [], []
    for node in nodes:
        item = index.by_node[node]
        episode = archive.episodes[archive.membership[node]]
        heading = f"{episode.channel} | {episode.phase} | {item.author} ({item.role}) | {item.timestamp}"
        whole.append((node, f"{heading}\n{item.text}"))
        available = spans(item)
        ranked = sorted(available, key=lambda part: (
            -sum(weighted[word] for word in sorted(query & terms(part.quote))), part.start,
        ))
        windows.extend((node, part, f"{heading}\n{part.quote}") for part in ranked[:MAX_SPANS])

    def score(entries):
        # Length sorting reduces ONNX padding, while keys restore the frozen bank order.
        entries = sorted(entries, key=lambda entry: len(entry[-1]))
        scores = engine.score(question, [entry[-1] for entry in entries])
        assert all(isfinite(value) for value in scores)
        return zip(entries, scores, strict=True)

    whole_scores = {row[0]: value for row, value in score(whole)}
    window_scores, winners, preference = {}, {}, {}
    for row, value in score(windows):
        node, part, _ = row
        if node not in window_scores or (value, -part.start) > (window_scores[node], -winners[node].start):
            window_scores[node], winners[node] = value, part
    for node in nodes:
        if node in winners and window_scores[node] > whole_scores[node]:
            preference[node] = winners[node]
    rank_full = sorted(nodes, key=lambda node: -whole_scores[node])
    rank_joint = sorted(nodes, key=lambda node: -max(whole_scores[node], window_scores.get(node, float("-inf"))))
    return rank_full, rank_joint, preference


def prepare(args):
    input_root = args.assets / BANK
    input_file = input_root / "packets.json"
    input_seal = read(input_root / "seal.json")
    original_file = args.assets / PREVIEWS
    assert input_seal["packets"] == sha(input_file) and input_seal["previews"] == sha(original_file)
    banks = read(input_file)
    originals = {row["case"]: row for row in map(json.loads, original_file.open())}
    assert banks.keys() == originals.keys()
    diagnostic, blind = cohort(args)
    assert len(diagnostic) == 54 and len(blind) == 48 and not diagnostic.intersection(blind)
    engine, model = minilm(args.assets)
    protocol = args.output / "plan.json"
    write(protocol, {"bank": sha(input_file), "original": sha(original_file), "model": model, "seed": SEED,
                     "diagnostic": sorted(diagnostic), "stratified": sorted(blind), "max_spans": MAX_SPANS,
                     "api_calls": 0})
    count = preview_meter(args.assets)
    sealed = {}
    for domain in CORPORA:
        archive, cases = domain_config(args.dataset_dir, domain)
        selected = sorted(cases.keys() & (diagnostic | blind))
        target = args.output / domain.lower()
        target.mkdir(exist_ok=True)
        result = {}
        for i, key in enumerate(selected, 1):
            checkpoint = target / f"{cases[key].case_id}.json"
            if checkpoint.exists():
                assert read(checkpoint)["plan"] == sha(protocol)
                result[key] = sha(checkpoint)
                continue
            initial = originals[key]
            frozen = [original_preview(archive, entry) for entry in initial["ids"]]
            hybrid = banks[key]["hybrid"]
            nodes = hybrid["rank"]
            assert len(set(nodes)) == len(nodes) <= 240 and not {item.node for item in frozen}.intersection(nodes)
            question = cases[key].query.partition(": ")[2]
            full, combined, preference = preview_score(engine, archive, question, nodes)
            words = terms(question) - SEARCH_NOISE
            records = {"hybrid": hybrid}
            for name, ranking in (("minilm_full", full), ("minilm_spans", combined), ("minilm_spans_visible", combined)):
                excerpts = preference if name == "minilm_spans_visible" else None
                records[name] = {"rank": ranking, "preview": pack(archive, frozen, ranking, words, {}, count,
                                                                   initial["tokens"], spans_by_node=excerpts)}
            write(checkpoint, {"plan": sha(protocol), "arms": records})
            result[key] = sha(checkpoint)
            if i % 8 == 0 or i == len(selected):
                print(domain, f"{i}/{len(selected)}", "paired window previews scored", flush=True)
        sealed[domain] = result
    assert {key for domain in sealed.values() for key in domain} == diagnostic | blind
    write(args.output / "seal.json", {"plan": sha(protocol), "domains": sealed})


def audit(args):
    from measure import contains, literal_evidence

    root = args.output
    plan = read(root / "plan.json")
    proof = read(root / "seal.json")
    assert proof["plan"] == sha(root / "plan.json")
    assert plan["original"] == sha(args.assets / PREVIEWS)
    originals = {row["case"]: row for row in map(json.loads, (args.assets / PREVIEWS).open())}
    groups, counts = defaultdict(lambda: defaultdict(Counter)), Counter()
    count = preview_meter(args.assets)
    for domain in CORPORA:
        archive, cases = domain_config(args.dataset_dir, domain)
        selected = proof["domains"][domain]
        tasks = {key: (domain, {"answer": cases[key].answer, "question": cases[key].query.partition(": ")[2]})
                 for key in selected}
        references = literal_evidence(archive, selected, tasks)
        diagnostic = set(plan["diagnostic"])
        for key, fingerprint in selected.items():
            path = root / domain.lower() / f"{cases[key].case_id}.json"
            assert sha(path) == fingerprint
            record = read(path)
            assert record["plan"] == proof["plan"]
            old = originals[key]
            ref = references[key]
            sources = set().union(*ref.values())
            starting = {row["id"] for row in old["ids"]}
            original_text = [original_preview(archive, row).quote.quote for row in old["ids"]]
            prior_shown = contains(original_text, ref)
            group = "diagnostic" if key in diagnostic else "stratified"
            for name in ARMS:
                entry = record["arms"][name]
                entries = entry["preview"]
                protected = old["ids"][:KEEP]
                bank = set(entry["rank"])
                entry_ids = {row["id"] for row in entries}
                assert entries[:len(protected)] == protected
                assert bank == set(record["arms"]["hybrid"]["rank"])
                assert len(entries) == len(entry_ids) <= LIMIT and entry_ids <= starting | bank
                rendered = [original_preview(archive, row) for row in entries]
                assert count("\n".join(item.render() for item in rendered)) <= old["tokens"]
                hit = bool(sources.intersection(row["id"] for row in entries))
                exhibited = contains([item.quote.quote for item in rendered], ref)
                groups[group][name].update(
                    queries=1, searchable=bool(ref), bank_hit=bool(sources.intersection(entry["rank"])),
                    first26=bool(sources.intersection(entry["rank"][:26])),
                    prior_source=bool(starting & sources), shown_before=prior_shown,
                    preview_source=hit, preview_phrase=exhibited, gained=exhibited and not prior_shown,
                    lost=prior_shown and not exhibited,
                )
            counts[group] += 1
    assert counts == {"diagnostic": 54, "stratified": 48}
    write(root / "audit.json", {"groups": groups, "seal": sha(root / "seal.json"), "api_calls": 0})
    print(json.dumps(groups, indent=2), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("prepare", "audit"))
    for name in ("assets", "dataset-dir", "output"):
        parser.add_argument(f"--{name}", type=Path, required=True)
    args = parser.parse_args()
    args.output.mkdir(exist_ok=True, parents=True)
    if args.mode == "prepare":
        prepare(args)
    else:
        sys.path.insert(0, str(args.assets.resolve() / "groupmem-selection-fusion-20261208"))
        audit(args)


if __name__ == "__main__":
    main()
