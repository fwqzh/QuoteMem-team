"""Test a local semantic relevance signal on the same original excerpt options."""

import argparse
from collections import Counter
from contextlib import closing
from dataclasses import replace
import json
from pathlib import Path
import sys

from examples.groupmem import CORPORA
from examples.groupmem_claim_review import ReviewSources
from examples.groupmem_depth_selection_trial import baseline_from, depth_sources
from examples.groupmem_evidence_budget import EvidenceBudget
from examples.groupmem_evidence_budget_trial import load_packets
from examples.groupmem_phrase_paths_trial import freeze, read, sha, tasks_for, transcript
from examples.groupmem_relation_index_trial import counter


def ranked_options(chooser, options, question, scorer):
    texts = []
    for item in options:
        span = item.excerpt
        source = span.message
        episode = chooser.archive.episodes[chooser.archive.membership[source.node]]
        texts.append(f"{source.channel}. {episode.phase}. {source.author}, {source.role}. {span.quote}")
    scores = scorer.score(question, texts)
    order = sorted(zip(scores, options, strict=True), key=lambda entry: (-entry[0], entry[1].rank,
                                                                         entry[1].excerpt.start))
    return [replace(item, affinity=0.78 / (1 + i / 30) + 0.22 * item.affinity)
            for i, (_, item) in enumerate(order)]


def run(assets, output):
    from measure import contains, literal_evidence
    from paired import load

    base = baseline_from(assets)
    sealed = read(output / "funnel.json")
    assert sealed["packets_sha256"] == sha(output / "packets.json")
    offline = read(output / "protocol.json")
    diagnostic = {case for case, statistics in sealed["cases"].items() if statistics["retrieved_original"]}
    test = set(offline["paid_roster"])
    selected = diagnostic | test
    raw = assets / "groupmem-evidence-paths-20261205"
    local = assets / "groupmem-deep-rerank-20261208/minilm-protocol.json"
    engine = read(local)["engine"]
    checkpoints = {
        raw / "model/model_qint8_arm64.onnx": engine["checkpoint_hash"],
        raw / "model/tokenizer.json": engine["tokenizer_hash"],
        raw / "offline.py": engine["wrapper_hash"],
    }
    assert all(sha(file) == expected for file, expected in checkpoints.items())
    model = load("semantic_evidence_budget_scorer", raw / "offline.py").LocalRerank(raw / "model", threads=6)
    count = counter(assets)
    old = load_packets(output)
    freeze(output / "semantic-protocol.json", {
        "inputs": {str(file): sha(file) for file in (Path(__file__), output / "funnel.json", output / "packets.json",
                   *checkpoints)},
        "diagnostic_cases": sorted(diagnostic), "sampled_cases": sorted(test),
        "budget": offline["extra_tokens"], "selection_inputs": "question, original excerpt, channel, speaker and phase",
        "api_calls": 0,
    })
    fingerprints = {}
    for domain, rank_file in depth_sources(assets).items():
        index = transcript(domain)
        resolve = ReviewSources(index)
        tasks = tasks_for(domain)
        ranking = read(rank_file)
        results = {}
        for case in sorted(selected & tasks.keys()):
            prefix = base[case]["evidence"]
            parts = resolve.packets(prefix)
            shown = {part["node"] for part in parts} | set(base[case]["opened"]) | set(base[case]["supplement"])
            row = tasks[case][1]
            chooser = EvidenceBudget(index, row["question"], row["asking_user_id"], [part["body"] for part in parts], count)
            nodes = [node for node in ranking[case]["contextual_hybrid"] if node not in shown]
            options = ranked_options(chooser, chooser.options(nodes), row["question"], model)
            arms = {}
            for arm in ("semantic", "semantic_coverage"):
                packet = chooser.pack(prefix, options, offline["extra_tokens"], balanced=arm == "semantic_coverage")
                assert packet["context"][:len(prefix)] == prefix and set(packet["new_nodes"]).isdisjoint(shown)
                arms[arm] = {"extras": packet["context"][len(prefix):], "ids": packet["new_nodes"],
                             "tokens": packet["extra_tokens"]}
            results[case] = arms
        path = output / f"{domain.lower()}-semantic.json"
        freeze(path, results)
        fingerprints[str(path)] = sha(path)
        print(f"Sealed {len(results)} semantic {domain} packets.", flush=True)
    freeze(output / "semantic-decks.json", fingerprints)

    audit = {"diagnostic": Counter(), "sample": Counter()}
    for domain in CORPORA:
        path = output / f"{domain.lower()}-semantic.json"
        assert sha(path) == fingerprints[str(path)]
        packets = read(path)
        index = transcript(domain)
        ranges = literal_evidence(index, packets.keys(), tasks_for(domain))
        for case, arms in packets.items():
            for name, roster in (("diagnostic", diagnostic), ("sample", test)):
                if case not in roster:
                    continue
                counts = audit[name]
                counts["n"] += 1
                if not ranges[case] or contains(base[case]["evidence"], ranges[case]):
                    continue
                counts["eligible"] += 1
                counts["previous_miss"] += not base[case]["correct"]
                for arm, content in {**old[case], **arms}.items():
                    hit = contains(content["extras"], ranges[case])
                    counts[arm] += hit
                    counts[arm + "_old_miss"] += hit and not base[case]["correct"]
    assert audit["diagnostic"]["n"] == len(diagnostic) and audit["sample"]["n"] == len(test)
    freeze(output / "semantic-audit.json", audit)
    print(json.dumps(audit, indent=2), flush=True)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--assets", type=Path, required=True)
    cli.add_argument("--output", type=Path, required=True)
    args = cli.parse_args()
    assets = args.assets.resolve()
    sys.path.insert(0, str(assets / "groupmem-selection-fusion-20261208"))
    sys.path.insert(0, str(assets / "groupmem-scoped-followup-20261208"))
    run(assets, args.output.resolve())


if __name__ == "__main__":
    main()
