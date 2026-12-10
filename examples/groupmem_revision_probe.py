"""Find semantically similar decision changes in held-out conversation domains."""

import argparse
from collections import Counter, defaultdict
from itertools import islice
from math import log
from pathlib import Path
import sys

import numpy as np

from examples.groupmem import CORPORA
from examples.groupmem_bge_segments import DIMENSIONS, READ_TOKENS, reader_packet
from examples.groupmem_claim_review import ReviewSources
from examples.groupmem_evidence_routes_trial import base, domain_config, read, sha, write
from examples.groupmem_qwen_dense_trial import bge_vectors
from examples.groupmem_reader_coverage_trial import fast_tokenizer
from examples.groupmem_revision_documents import replacement_document
from examples.groupmem_revision_documents_trial import change_labels, complement, event_bank
from examples.groupmem_subject_links_trial import CUTS, DEPTH, dense_bank


PRIOR_WEIGHT = 0.025
INVENTORY_CUTS = (100, 500, 1500)
REVISION_PACKETS = "groupmem-revision-discourse-joint-20261210"


def source_vectors(args, archive, domain, cases):
    nodes = sorted(archive.transcript.by_node)
    heads, _, queries = bge_vectors(args.assets, domain, nodes, sorted(cases), cases)
    root = args.assets / "groupmem-bge-segments-20261210" / domain.lower()
    index = read(root / "index.json")
    vector_file, span_file = root / "continuations.npy", root / "offsets.json"
    assert index["source_blob"] == CORPORA[domain][0]
    assert index["vectors_sha256"] == sha(vector_file) and index["offsets_sha256"] == sha(span_file)
    positions = {node: position for position, node in enumerate(nodes)}
    continuations = np.load(vector_file, allow_pickle=False).astype(np.float32)
    spans = read(span_file)
    assert continuations.shape == (len(spans), DIMENSIONS) and np.isfinite(continuations).all()
    assert all(0 <= left < right <= len(archive.transcript.by_node[node].text) for node, left, right in spans)
    owner = np.array([*range(len(nodes)), *(positions[node] for node, _, _ in spans)])
    vectors = np.concatenate((heads, continuations))
    vector_proof = {
        "transcript": index["source_blob"], "segments": sha(root / "index.json"),
        "leading": sha(args.assets / "groupmem-contextual-index-20261207" / f"bge-{domain.lower()}" / "complete.json"),
    }
    return nodes, positions, owner, vectors, queries, vector_proof


def segment_max(values, owner, count):
    """Map segment scores to source IDs after combining the signals on each segment."""
    output = np.full(count, -np.inf, dtype=values.dtype)
    np.maximum.at(output, owner, values)
    return output


def source_pairs(archive):
    """Match an explicit replacement to a similar source with no explicit replacement."""
    sources = archive.transcript.by_node
    positives = {node for node, message in sources.items() if replacement_document(message, discourse=True)}
    by_episode = defaultdict(list)
    for node, message in sources.items():
        if node not in positives and len(message.text) >= 45:
            by_episode[archive.membership[node]].append(message)
    for node in sorted(positives):
        message = sources[node]
        episode = archive.membership[node]
        candidates = by_episode[episode]
        if not candidates:
            continue
        control = min(candidates, key=lambda other: (
            other.role != message.role,
            abs(log(len(message.text) / len(other.text))),
            abs((message.time - other.time).total_seconds()),
            other.node,
        ))
        yield node, control.node


def fit(args, domain, archive):
    nodes, positions, owner, vectors, _, proof = source_vectors(args, archive, domain, {})
    pooled = np.zeros((len(nodes), DIMENSIONS), dtype=np.float32)
    np.add.at(pooled, owner, vectors)
    pooled /= np.maximum(np.linalg.norm(pooled, axis=1, keepdims=True), 1e-10)
    pairs = list(source_pairs(archive))
    assert pairs
    positive, negative = zip(*[(positions[left], positions[right]) for left, right in pairs])
    return pooled[list(positive)] - pooled[list(negative)], {"pairs": pairs, "vectors": proof}


def rank_nodes(nodes, values, seen=(), limit=max(CUTS)):
    ordering = np.argsort(-values, kind="stable")
    return list(islice((nodes[i] for i in ordering if nodes[i] not in seen), limit))


def prepare(args):
    rows, baseline = base(args.assets)
    previous = args.assets / REVISION_PACKETS
    prior_seal = read(previous / "seal.json")
    prior_rankings = previous / "packets.json"
    assert prior_seal["baseline"] == sha(baseline) and prior_seal["packets"] == sha(prior_rankings)
    prior = read(prior_rankings)
    measure = fast_tokenizer(args.assets)
    fitted, training = {}, {}
    for domain in CORPORA:
        archive, _ = domain_config(args.dataset_dir, domain)
        fitted[domain], training[domain] = fit(args, domain, archive)
        print(f"{domain}: {len(fitted[domain])} source-only matched examples", flush=True)

    outputs, inventories, folds = {}, {}, {}
    for domain in CORPORA:
        training_domains = [other for other in CORPORA if other != domain]
        direction = np.concatenate([fitted[other] for other in training_domains]).mean(axis=0)
        direction /= np.linalg.norm(direction)
        archive, cases = domain_config(args.dataset_dir, domain)
        nodes, _, owner, vectors, queries, proof = source_vectors(args, archive, domain, cases)
        assert proof == training[domain]["vectors"]
        per_segment = vectors @ direction
        prior_score = segment_max(per_segment, owner, len(nodes))
        scale = max(float(prior_score.std()), 1e-8)
        segment_bias = PRIOR_WEIGHT * np.clip((per_segment - prior_score.mean()) / scale, -2, 2)
        inventories[domain] = rank_nodes(nodes, prior_score, limit=max(INVENTORY_CUTS))
        dense, dense_sha = dense_bank(args.assets, domain)
        events, event_sha = event_bank(args.assets, domain, baseline)
        folds[domain] = {"train": training_domains, "vector_inputs": proof, "dense": dense_sha, "event": event_sha}
        scores = queries @ vectors.T
        resolver = ReviewSources(archive)
        for index, key in enumerate(sorted(cases)):
            question = cases[key].query.partition(": ")[2]
            prefix = rows[key]["evidence"]
            assert measure(prefix) == rows[key]["reader_tokens"]
            seen = {item["node"] for item in resolver.packets(prefix)} | set(rows[key]["opened"])
            dense_control = rank_nodes(nodes, segment_max(scores[index], owner, len(nodes)), seen)
            # Confirm parity with the archived dense lane at the reader cutoff.
            assert dense_control[:DEPTH] == dense[key]["complete"][:DEPTH], key
            enhanced = segment_max(scores[index] + segment_bias, owner, len(nodes))
            ranked = rank_nodes(nodes, enhanced, seen)
            event = events[key]["event_keys"]["ranked"]
            all_ranks = {
                "dense": dense_control,
                "event": event,
                "revision_documents": prior[key]["event_plus_revision"]["ranked"],
                "similarity_plus_probe": ranked,
                "event_plus_probe": complement(question, event, ranked),
            }
            outputs[key] = {}
            for label, order in all_ranks.items():
                assert not seen.intersection(order) and len(order) == len(set(order))
                context, selected, extra = reader_packet(prefix, order[:DEPTH], archive, measure)
                assert context[:len(prefix)] == prefix and extra <= READ_TOKENS
                outputs[key][label] = {"ranked": order, "packed": [item["node"] for item in selected], "extra": extra}
        print(f"{domain}: {len(cases)} held-out questions ranked across {len(nodes)} sources", flush=True)
    assert outputs.keys() == rows.keys()
    ranking, inventory = args.output / "rankings.json", args.output / "inventories.json"
    write(ranking, outputs)
    write(inventory, inventories)
    write(args.output / "seal.json", {
        "baseline": sha(baseline), "rankings": sha(ranking), "inventories": sha(inventory),
        "revision_documents": sha(prior_rankings), "source_pairs": training, "folds": folds,
        "prior_weight": PRIOR_WEIGHT, "api_calls": 0,
    })


def audit(args):
    from measure import contains, literal_evidence

    baseline, path = base(args.assets)
    seal = read(args.output / "seal.json")
    rankings, inventory = args.output / "rankings.json", args.output / "inventories.json"
    assert seal["baseline"] == sha(path) and seal["rankings"] == sha(rankings)
    assert seal["inventories"] == sha(inventory)
    ranked, inventories = read(rankings), read(inventory)
    rescue = read(args.assets / "groupmem-missing-update-probe-20261210" / "rescue-source-audit.json")
    assert rescue["baseline_sha256"] == sha(path)
    cited = {item["case"]: set(item["appended"]) for subset in rescue["cases"].values() for item in subset}
    groups, discovery, exposure = {}, {}, {}
    for domain in CORPORA:
        archive, cases = domain_config(args.dataset_dir, domain)
        annotations = change_labels(args.dataset_dir, domain).keys()
        found = {left for left, _ in seal["source_pairs"][domain]["pairs"]}
        discovery[domain] = {"annotated": len(annotations), "explicit_pattern": len(found & annotations)}
        for limit in INVENTORY_CUTS:
            hits = set(inventories[domain][:limit]) & annotations
            discovery[domain][f"top_{limit}"] = len(hits)
            discovery[domain][f"outside_explicit_at_{limit}"] = len(hits - found)
        tasks = {key: (domain, {"answer": case.answer, "question": case.query.partition(": ")[2]})
                 for key, case in cases.items()}
        match = literal_evidence(archive, cases, tasks)
        for key, case in cases.items():
            literal = match[key]
            unknown = not baseline[key]["correct"] and bool(literal) and not contains(baseline[key]["evidence"], literal)
            matching = set().union(*literal.values()) if unknown else set()
            labels = ["all", case.category]
            if key in cited:
                labels.append("rescue_source_cases")
            exposure[key] = {}
            for arm, route in ranked[key].items():
                packed = set(route["packed"])
                witnessed = cited.get(key, set())
                whole_witness = bool(witnessed) and witnessed <= packed
                any_witness = bool(packed & witnessed)
                hits = sorted(packed & matching)
                changed = route["packed"] != ranked[key]["event"]["packed"]
                at_cut = {cut: set(route["ranked"][:cut]) for cut in CUTS}
                exposure[key][arm] = {"new_literal": hits, "any_rescue_source": any_witness,
                                      "all_rescue_sources": whole_witness, "changed": changed,
                                      "rescue_sources_in_first_26": sorted(at_cut[DEPTH] & witnessed)}
                for label in labels:
                    counts = groups.setdefault(label, {}).setdefault(arm, Counter())
                    counts.update(cases=1, eligible_literal=unknown, new_literal=bool(hits), changed=changed,
                                  earlier_correct_changed=changed and baseline[key]["correct"],
                                  any_rescue_source=any_witness, all_rescue_sources=whole_witness)
                    for cut, offered in at_cut.items():
                        counts[f"literal_at_{cut}"] += bool(offered & matching)
                        counts[f"rescue_at_{cut}"] += bool(offered & witnessed)
    write(args.output / "audit.json", {
        "groups": groups, "inventory": discovery, "cases": exposure,
        "rankings": sha(rankings), "reference_witnesses": sha(args.assets / "groupmem-missing-update-probe-20261210" /
                                                              "rescue-source-audit.json"),
        "api_calls": 0,
    })
    print(groups["knowledge_update"], discovery, flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=("prepare", "audit"))
    parser.add_argument("--dataset-dir", type=Path, required=True)
    parser.add_argument("--assets", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    if args.stage == "prepare":
        prepare(args)
    else:
        sys.path.insert(0, str(args.assets / "groupmem-selection-fusion-20261208"))
        audit(args)


if __name__ == "__main__":
    main()
