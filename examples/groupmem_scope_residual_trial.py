"""Compare title-stripped and full-question embeddings against matched scoped originals."""

import argparse
from collections import Counter
from itertools import zip_longest
from pathlib import Path
import sys

import numpy as np

from examples.groupmem import CORPORA
from examples.groupmem_bge_segments import READ_TOKENS, reader_packet
from examples.groupmem_bge_segments_trial import get_encoder
from examples.groupmem_claim_review import ReviewSources
from examples.groupmem_evidence_routes_trial import base, domain_config, read, sha, write
from examples.groupmem_qwen_dense_trial import bge_vectors
from examples.groupmem_reader_coverage_trial import fast_tokenizer
from examples.groupmem_revision_documents_trial import EVENT_BANK, event_bank
from examples.groupmem_scope_residual import ScopeResidual
from examples.groupmem_subject_links_trial import DEPTH


ARMS = ("event", "scope_full", "scope_residual", "event_plus_full", "event_plus_residual")
DEPTHS = (10, DEPTH, 100)
EVENT_ARMS = ("scope_event_full", "scope_event_residual", "global_plus_scope_events")



def interleave(queues, limit=100):
    """Reserve an equal opportunity for each discussion and remove duplicate source IDs."""
    return list(dict.fromkeys(node for row in zip_longest(*queues) for node in row if node is not None))[:limit]


def expand_span_scores(base, vectors, spans, owners):
    scores = vectors @ spans.T
    for result, extra in zip(base, scores, strict=True):
        np.maximum.at(result, owners, extra)
    return base


def scoped_event_scores(assets, domain, model, positions, vectors):
    root = assets / EVENT_BANK / domain.lower()
    index_path, proof_path = root / "index.json", root / "vectors.json"
    proof = read(proof_path)
    vector_path = root / "event_keys.npy"
    if proof["index"] != sha(index_path) or proof["vectors"]["event_keys"] != sha(vector_path):
        raise ValueError("Contextual event index failed verification")
    index = read(index_path)
    assert index["source"] == CORPORA[domain][0] and index["model"] == model["model_hash"]
    owners = np.asarray([positions[node] for node, *_ in index["events"]])
    values = np.load(vector_path, allow_pickle=False).astype(np.float32)
    assert values.shape == (len(owners), vectors.shape[-1]) and np.isfinite(values).all()
    base = np.full((len(vectors), len(positions)), -np.inf, dtype=np.float32)
    return expand_span_scores(base, vectors, values, owners), sha(proof_path)


def ranked_in_scopes(scores, qids, positions, plan, question):
    queues = ([], [])
    for item in plan:
        for group, query in zip(queues, (question, item.question), strict=True):
            signal = scores[qids[query]]
            relevant = (node for node in item.nodes if np.isfinite(signal[positions[node]]))
            group.append(sorted(relevant, key=lambda node: (-signal[positions[node]], node))[:100])
    return tuple(interleave(group) for group in queues)


def rank(args):
    rows, baseline = base(args.assets)
    encoder, _, model = get_encoder(args.assets)
    measure = fast_tokenizer(args.assets)
    saved = {}
    for domain in CORPORA:
        archive, questions = domain_config(args.dataset_dir, domain)
        scope = ScopeResidual(archive)
        resolver = ReviewSources(archive)
        events, event_sha = event_bank(args.assets, domain, baseline)
        nodes = sorted(archive.transcript.by_node)
        positions = {node: index for index, node in enumerate(nodes)}
        keys = sorted(questions)
        full, _, _ = bge_vectors(args.assets, domain, nodes, keys, questions)
        directory = args.assets / "groupmem-bge-segments-20261210" / domain.lower()
        provenance = read(directory / "index.json")
        assert provenance["source_blob"] == CORPORA[domain][0] and provenance["model"] == model["model_hash"]
        assert provenance["offsets_sha256"] == sha(directory / "offsets.json")
        assert provenance["vectors_sha256"] == sha(directory / "continuations.npy")
        owners = [positions[node] for node, *_ in read(directory / "offsets.json")]
        suffixes = np.load(directory / "continuations.npy", allow_pickle=False).astype(np.float32)
        originals = {key: questions[key].query.partition(": ")[2] for key in keys}
        plans, queries = {}, set(originals.values())
        for key in keys:
            row, question = rows[key], originals[key]
            visible = {p["node"] for p in resolver.packets(row["evidence"])} | set(row["opened"])
            order = events[key]["event_keys"]["ranked"]
            plans[key] = scope.queries(question, row["opened"], order, visible)
            queries.update(item.question for item in plans[key])
        queries = sorted(queries)
        qids = {q: idx for idx, q in enumerate(queries)}
        vectors = encoder.encode(["Represent this sentence for searching relevant passages: " + q for q in queries])
        scores = expand_span_scores(vectors @ full.T, vectors, suffixes, np.asarray(owners))
        if args.event_spans:
            event_scores, event_vector_sha = scoped_event_scores(args.assets, domain, model, positions, vectors)
        results = {}
        for key in keys:
            question = originals[key]
            order = events[key]["event_keys"]["ranked"]
            prefix = rows[key]["evidence"]
            original_context_size = measure(prefix)
            assert original_context_size == rows[key]["reader_tokens"]
            control, residual = ranked_in_scopes(scores, qids, positions, plans[key], question)
            if not any(item.removed for item in plans[key]):
                assert control == residual
            arms = {"event": order, "scope_full": control, "scope_residual": residual,
                    "event_plus_full": interleave((order, control)),
                    "event_plus_residual": interleave((order, residual))}
            if args.event_spans:
                scoped_full, scoped_residual = ranked_in_scopes(event_scores, qids, positions, plans[key], question)
                arms.update(scope_event_full=scoped_full, scope_event_residual=scoped_residual,
                            global_plus_scope_events=interleave((order, scoped_residual)))
            record = results[key] = {"scopes": [[item.key, item.removed, len(item.nodes)] for item in plans[key]]}
            for label, ranking in arms.items():
                context, packed, extra = reader_packet(prefix, ranking[:DEPTH], archive, measure)
                assert context[:len(prefix)] == prefix and extra <= READ_TOKENS
                record[label] = {"ranking": ranking, "packed": [item["node"] for item in packed], "extra": extra}
        path = args.output / f"{domain.lower()}.json"
        write(path, results)
        saved[domain] = {"ranked": sha(path), "event": event_sha, "continuations": provenance}
        if args.event_spans:
            saved[domain]["event_vectors"] = event_vector_sha
        print(domain, len(results), len(queries), "queries sealed", flush=True)
    seal = {"baseline": sha(baseline), "domains": saved, "model": model["model_hash"]}
    if args.event_spans:
        seal["event_spans"] = True
    write(args.output / "seal.json", seal)


def audit(args):
    from measure import contains, literal_evidence

    rows, baseline = base(args.assets)
    proof = read(args.output / "seal.json")
    assert proof["baseline"] == sha(baseline)
    outcomes, groups, opportunities = {}, {}, {}
    arms = (*ARMS, *EVENT_ARMS) if proof.get("event_spans") else ARMS
    for domain in CORPORA:
        archive, questions = domain_config(args.dataset_dir, domain)
        scope = ScopeResidual(archive)
        resolver = ReviewSources(archive)
        path = args.output / f"{domain.lower()}.json"
        assert proof["domains"][domain]["ranked"] == sha(path)
        results = read(path)
        assert results.keys() == questions.keys()
        tasks = {key: (domain, {"answer": item.answer, "question": item.query.partition(": ")[2]})
                 for key, item in questions.items()}
        references = literal_evidence(archive, questions, tasks)
        for key, record in results.items():
            matching = set().union(*references[key].values())
            gap = bool(matching) and not contains(rows[key]["evidence"], references[key])
            used = any(removed for _, removed, _ in record["scopes"])
            outcomes[key] = details = {"gap": gap, "strip_applied": used}
            group_names = ["all"]
            if used:
                group_names.append("title_removed")
            if gap and not rows[key]["correct"]:
                seen = {p["node"] for p in resolver.packets(rows[key]["evidence"])} | set(rows[key]["opened"])
                available = set()
                for group, _, count in record["scopes"]:
                    candidates = set(scope.scope[tuple(group)]) - seen
                    assert len(candidates) == count
                    available.update(candidates.intersection(matching))
                opportunities[key] = {"reachable": sorted(available), "title_removed": used}
                group_names.append("prior_misses_with_source")
                if used:
                    group_names.append("prior_misses_with_title_removed")
            for label in arms:
                arm = record[label]
                matches = sorted(matching.intersection(arm["packed"])) if gap else []
                details[label] = matches
                for group in group_names:
                    stats = groups.setdefault(group, {}).setdefault(label, Counter())
                    stats.update(cases=1, packed=bool(matches))
                    for cut in DEPTHS:
                        stats[f"top{cut}"] += gap and bool(matching.intersection(arm["ranking"][:cut]))
    assert outcomes.keys() == rows.keys()
    write(args.output / "audit.json", {"groups": groups, "cases": outcomes, "proof": proof, "api_calls": 0})
    reach = sum(bool(item["reachable"]) for item in opportunities.values())
    write(args.output / "scope-opportunities.json", {
        "cases": opportunities, "reachable": reach, "total": len(opportunities),
        "rank_seal": sha(args.output / "seal.json"), "api_calls": 0,
    })
    for group, stats in groups.items():
        print(group, stats, flush=True)
    print(reach, "/", len(opportunities), "eligible misses reachable in opened topics.", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=("rank", "audit"))
    parser.add_argument("--event-spans", action="store_true", help="Also score event excerpts within each scope")
    parser.add_argument("--dataset-dir", type=Path, required=True)
    parser.add_argument("--assets", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    if args.stage == "rank":
        rank(args)
    else:
        sys.path.insert(0, str(args.assets / "groupmem-selection-fusion-20261208"))
        audit(args)


if __name__ == "__main__":
    main()
