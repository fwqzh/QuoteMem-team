"""Compare sparse original-clause retrieval with dense ranking in the same topics."""

import argparse
from collections import defaultdict
from itertools import zip_longest
import json
from pathlib import Path
import sys

from examples.groupmem_claim_review import ReviewSources
from examples.groupmem_topic_clauses import TopicClauses
from examples.groupmem_topic_time import TopicTime
from examples.groupmem_topic_time_trial import read, unique


LIMIT = 36


def replay(assets, output):
    sys.path.insert(0, str(assets / "groupmem-scoped-followup-20261208"))
    from compare import CORPORA, FRESH, EpisodeIndex, literal_evidence, load_stream, pair_metrics, sha, tasks_for, verified, write
    from measure import contains
    from paired import freeze

    fixed = assets / "groupmem-topic-time-20261210"
    imported = read(fixed / "audit.json")
    protocol = fixed / "protocol.json"
    assert sha(protocol) == imported["protocol_sha256"]
    cases = set(read(protocol)["cases"])
    prior = FRESH / "pairs.jsonl"
    assert sha(prior) == read(protocol)["frozen_baseline"]
    base = {row["case"]: row for row in load_stream(prior) if row["case"] in cases}
    assert base.keys() == cases and len(cases) == 655
    freeze(output / "protocol.json", {
        "cases": sorted(cases), "maximum": LIMIT,
        "source_scope": "same full topics as the opened-source arm of the topic-time experiment",
        "gate": "at least five net additional matches for clause mixture against the matched full-topic dense ranking",
        "diagnostic_scope": "prior misses with matchable phrases outside their existing evidence",
        "primary": "matching original message in the first 36 unseen sources; independently record visible excerpts",
        "candidate_audit": sha(fixed / "audit.json"), "code": sha(Path(__file__)),
        "ranker": sha(Path("examples/groupmem_topic_clauses.py")), "model_calls": 0,
    })
    sources = {}
    for domain, (source_hash, _) in sorted(CORPORA.items()):
        case_tasks = tasks_for(domain)
        chosen = sorted(cases & case_tasks.keys())
        frozen = fixed / f"{domain.lower()}-ranks.json"
        assert sha(frozen) == imported["ranking_hashes"][domain.lower()]
        rankings = read(frozen)
        path = Path("groupmem-source/data/final") / domain / f"synthetic_domain_channels_rolevariants_{domain}.json"
        archive = EpisodeIndex(json.loads(verified(path, source_hash)), declared=True)
        topics = TopicTime(archive)
        resolver = ReviewSources(archive)
        ranker = TopicClauses(topics)
        packets = {}
        for case in chosen:
            item = rankings[case]["opened"]
            seeds = sorted(item["positions"], key=item["positions"].get)
            exclude = {entry["node"] for entry in resolver.packets(base[case]["evidence"])} | set(base[case]["opened"])
            _, pool, _ = topics.pools(seeds, exclude=exclude)
            assert len(pool) == item["topic_size"]
            question = case_tasks[case][1]["question"]
            selections = ranker.rank(question, pool, limit=LIMIT)
            clauses = {part.message.node: [part.start, part.end] for part in selections}
            dense = item["ranks"]["topic"]
            mixed = [node for pair in zip_longest(dense, clauses) for node in pair]
            arms = {
                "dense": dense,
                "clauses": unique(clauses, dense, count=LIMIT),
                "mixed": unique(mixed, count=LIMIT),
            }
            assert all(len(value) == len(set(value)) == LIMIT and not set(value) & exclude for value in arms.values())
            packets[case] = {"arms": arms, "offsets": clauses}
        freeze(output / f"{domain.lower()}-clauses.json", packets)
        sources[domain] = (archive, chosen, case_tasks)
        print(f"Verified {len(chosen)} {domain} clause rankings.", flush=True)

    groups = defaultdict(list)
    for domain, (archive, chosen, records) in sources.items():
        packets = read(output / f"{domain.lower()}-clauses.json")
        possible = literal_evidence(archive, chosen, records)
        for case in chosen:
            clues = possible[case]
            if not clues or base[case]["correct"] or contains(base[case]["evidence"], clues):
                continue
            assert case in packets
            witnesses = set().union(*clues.values())
            packet = packets[case]
            result = {mode: bool(witnesses & set(ranking)) for mode, ranking in packet["arms"].items()}
            excerpts = []
            for node, (start, end) in packet["offsets"].items():
                original = archive.transcript.by_node[node]
                assert 0 <= start < end <= len(original.text)
                if node in packet["arms"]["mixed"]:
                    excerpts.append(original.text[start:end])
            result["visible_in_mixed_clauses"] = contains(excerpts, clues)
            for key in ("all", base[case]["category"]):
                groups[key].append(result)
    scores = {}
    for key, rows in groups.items():
        scores[key] = {
            "n": len(rows), **{mode: sum(row[mode] for row in rows) for mode in rows[0]},
            "mixed_vs_dense": pair_metrics([(row["dense"], row["mixed"]) for row in rows]),
        }
    assert scores["all"]["n"] == imported["groups"]["uncovered_errors"]["n"]
    assert scores["all"]["dense"] == imported["groups"]["uncovered_errors"]["conditions"]["opened@36"]["topic"]
    write(output / "audit.json", {"queries": len(cases), "groups": scores, "requests": 0,
                                  "protocol_sha256": sha(output / "protocol.json")})
    print(scores, flush=True)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--assets", type=Path, required=True)
    cli.add_argument("--output", type=Path, required=True)
    args = cli.parse_args()
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    replay(args.assets.resolve(), output)


if __name__ == "__main__":
    main()
