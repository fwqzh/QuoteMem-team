"""Measure topic-time candidate coverage over frozen GroupMemBench inputs."""

import argparse
from collections import defaultdict
from itertools import zip_longest
import json
from pathlib import Path
from statistics import mean
import sys
from time import perf_counter

import numpy as np

from examples.groupmem_claim_review import ReviewSources
from examples.groupmem_topic_time import ANCHOR_LIMIT, MIN_DENSITY, MIN_SPAN, RADIUS, TopicTime
from quotemem_team.store import digest


CUTOFFS = (10, 26, 36)
MODES = ("dense", "topic", "topic_time", "dense_plus_topic_time")


def read(path):
    return json.loads(path.read_text())


def best_sources(universe, positions, values, count):
    return sorted(universe, key=lambda node: (-float(values[positions[node]]), node))[:count]


def unique(*lanes, count):
    return list(dict.fromkeys(node for lane in lanes for node in lane if node is not None))[:count]


def rank(index, question, opened, seen, ordering, values, positions):
    count = max(CUTOFFS)
    seeds = index.anchors(question, opened=opened)
    intervals, topics, timed = index.pools(seeds, exclude=seen)
    dense = [node for node in ordering if node not in seen][:count]
    a = best_sources(topics, positions, values, count)
    b = best_sources(timed, positions, values, count)
    mixed = [node for pair in zip_longest(dense, b) for node in pair]
    return {
        "positions": {node: offset for offset, node in enumerate(seeds)},
        "clusters": [list(entry.anchors) for entry in intervals],
        "topic_size": len(topics), "time_size": len(timed),
        "ranks": {
            "dense": dense,
            "topic": unique(a, dense, count=count),
            "topic_time": unique(b, dense, count=count),
            "dense_plus_topic_time": unique(mixed, count=count),
        },
    }


def compare(output, sources, base, tasks, include):
    from compare import literal_evidence, pair_metrics, sha, write
    from measure import contains

    matches = []
    for domain, (archive, domain_cases) in sources.items():
        content = read(output / f"{domain}-ranks.json")
        assert content.keys() == set(domain_cases)
        clues = literal_evidence(archive, domain_cases, tasks)
        for case in domain_cases:
            if not clues[case]:
                continue
            references = set().union(*clues[case].values())
            present = contains(base[case]["evidence"], clues[case])
            row = {
                "case": case, "category": base[case]["category"],
                "prior_wrong": not base[case]["correct"], "base_has_phrase": present,
                "matches": {
                    seed: {
                        str(k): {mode: bool(references.intersection(arm[mode][:k])) for mode in MODES}
                        for k in CUTOFFS
                    }
                    for seed, packet in content[case].items()
                    for arm in (packet["ranks"],)
                },
            }
            matches.append(row)

    results = defaultdict(list)
    for row in matches:
        results["all"].append(row)
        if row["prior_wrong"] and not row["base_has_phrase"]:
            results["uncovered_errors"].append(row)
            results["uncovered_" + row["category"]].append(row)
    metrics = {}
    for group, rows in sorted(results.items()):
        by_condition = {}
        for seed in ("bm25", "opened"):
            for k in CUTOFFS:
                values = [row["matches"][seed][str(k)] for row in rows]
                by_condition[f"{seed}@{k}"] = {
                    **{mode: sum(value[mode] for value in values) for mode in MODES},
                    "time_vs_topic": pair_metrics([(value["topic"], value["topic_time"]) for value in values]),
                    "mixed_vs_dense": pair_metrics([(value["dense"], value["dense_plus_topic_time"]) for value in values]),
                }
        metrics[group] = {"n": len(rows), "conditions": by_condition}
    report = {
        "ranked": len(include), "eligible": len(matches), "model_requests": 0,
        "groups": metrics, "matches": matches,
        "protocol_sha256": sha(output / "protocol.json"),
        "ranking_hashes": {domain: sha(output / f"{domain}-ranks.json") for domain in sources},
    }
    write(output / "audit.json", report)
    print(json.dumps(metrics.get("uncovered_errors", {}), indent=2), flush=True)
    return report


def replay(asset_path, output):
    sys.path.insert(0, str(asset_path / "groupmem-contextual-index-20261207"))
    sys.path.insert(0, str(asset_path / "groupmem-scoped-followup-20261208"))
    from compare_dense import MODEL, SPANS, matrices
    from compare import CORPORA, FRESH, RESERVE, REVISION, EpisodeIndex, load_stream, sha, tasks_for, verified, write
    from paired import freeze, load

    basefile = FRESH / "pairs.jsonl"
    assert sha(basefile) == read(FRESH / "audit.json")["file_hashes"]["pairs.jsonl"]
    base = {row["case"]: row for row in load_stream(basefile)}
    reserved = set(read(RESERVE)["cases"])
    assert len(base) == 715 and len(reserved) == 60 and reserved <= base.keys()
    include = base.keys() - reserved
    source_model = read(SPANS / "encode-protocol.json")
    for filename, field in (("model_quantized.onnx", "model_hash"), ("tokenizer.json", "tokenizer_hash")):
        assert sha(MODEL / filename) == source_model[field]
    module = load("topic_time_encoder", SPANS / "encode.py")
    embedder = module.Embedder(MODEL, 6)
    freeze(output / "protocol.json", {
        "dataset": REVISION, "cases": sorted(include), "cutoffs": list(CUTOFFS), "gate": (
            "opened@26 mixed vs dense adds at least five net uncovered errors; "
            "opened@26 within windows also beats the same full topics"
        ),
        "anchor_count": ANCHOR_LIMIT, "radius_hours": RADIUS.total_seconds() / 3600,
        "floor_hours": MIN_SPAN.total_seconds() / 3600, "density": MIN_DENSITY,
        "grouping": "same channel and topic, with phase as fallback",
        "encoder": source_model["model_hash"], "code": sha(Path(__file__)),
        "helper": sha(Path("examples/groupmem_topic_time.py")), "frozen_baseline": sha(basefile),
        "reserved_cohort": sha(RESERVE), "provider_calls": 0,
    })
    tasks, sources = {}, {}
    prepared = set()
    stats = {}
    for domain, (source_hash, _) in sorted(CORPORA.items()):
        began = perf_counter()
        domain_tasks = tasks_for(domain)
        cases = sorted(include & domain_tasks.keys())
        tasks.update({case: domain_tasks[case] for case in cases})
        path = Path("groupmem-source/data/final") / domain / f"synthetic_domain_channels_rolevariants_{domain}.json"
        archive = EpisodeIndex(json.loads(verified(path, source_hash)), declared=True)
        route = TopicTime(archive)
        originals = archive.transcript
        resolver = ReviewSources(archive)
        nodes = sorted(originals.by_node)
        positions = {node: index for index, node in enumerate(nodes)}
        (documents, _), _ = matrices(domain, originals)
        questions = [tasks[case][1]["question"] for case in cases]
        query = embedder.encode([module.QUERY_PREFIX + question for question in questions])
        records = {}
        for case, question, values in zip(cases, questions, query @ documents.T, strict=True):
            ordering = [nodes[index] for index in np.argsort(-values, kind="stable")]
            record = base[case]
            opened = record["opened"]
            seen = {packet["node"] for packet in resolver.packets(record["evidence"])} | set(opened)
            case_result = {
                seed: rank(route, question, preseed, seen, ordering, values, positions)
                for seed, preseed in (("bm25", ()), ("opened", opened))
            }
            for side in case_result.values():
                assert side["time_size"] <= side["topic_size"]
                for ids in side["ranks"].values():
                    assert len(ids) == len(set(ids)) == max(CUTOFFS) and not seen.intersection(ids)
            records[case] = case_result
        freeze(output / f"{domain.lower()}-ranks.json", records)
        prepared.update(cases)
        stats[domain] = {"queries": len(cases), "mean_pool": {
            seed: {name: round(mean(record[seed][name] for record in records.values()), 1)
                   for name in ("topic_size", "time_size")} for seed in ("bm25", "opened")
        }}
        print(f"Verified {domain} source pools for {len(cases)} questions in {perf_counter() - began:.1f}s.", flush=True)
        sources[domain.lower()] = (archive, cases)
    assert prepared == include
    result = compare(output, sources, base, tasks, include)
    result["retrieval_stats"] = stats
    result["uncovered_digest"] = digest(result["groups"]["uncovered_errors"])
    write(output / "audit.json", result)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--assets", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    replay(args.assets.resolve(), output)


if __name__ == "__main__":
    main()
