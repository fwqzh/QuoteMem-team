"""Compare dense event keys and control messages on the complete source archive."""

import argparse
from collections import Counter, defaultdict
from pathlib import Path
import sys

import numpy as np

from examples.groupmem import CORPORA
from examples.groupmem_bge_segments import READ_TOKENS, reader_packet, render_selection
from examples.groupmem_bge_segments_trial import get_encoder
from examples.groupmem_claim_review import ReviewSources
from examples.groupmem_event_index import decision_keys
from examples.groupmem_evidence_routes_trial import base, domain_config, read, sha, write
from examples.groupmem_qwen_dense_trial import bge_vectors, highest
from examples.groupmem_reader_coverage_trial import fast_tokenizer
from examples.groupmem_subject_links_trial import CUTS, DEPTH, dense_bank


ARMS = ("dense", "event_messages", "event_quotes", "event_keys", "fused", "event_key_spans")


def catalog(root, archive, domain, encoder, pin):
    root.mkdir(exist_ok=True, parents=True)
    events = list(decision_keys(archive))
    raw = root / "index.json"
    manifest = {"source": CORPORA[domain][0], "model": pin["model_hash"], "tokenizer": pin["tokenizer_hash"],
                "events": [[item.span.message.node, item.span.start, item.span.end,
                            list(item.cues), [item.parent.message.node, item.parent.start, item.parent.end]
                            if item.parent else None] for item in events]}
    write(raw, manifest)
    proof = root / "vectors.json"
    paths = {arm: root / f"{arm}.npy" for arm in ("event_quotes", "event_keys")}
    if not proof.exists():
        for arm, texts in (
            ("event_quotes", [entry.quote_key() for entry in events]),
            ("event_keys", [entry.contextual_key(archive) for entry in events]),
        ):
            print(domain, arm, len(texts), "encoding", flush=True)
            vectors = encoder.encode(texts).astype(np.float16)
            assert vectors.shape == (len(events), 384) and np.isfinite(vectors).all()
            scratch = paths[arm].with_suffix(".tmp")
            with scratch.open("wb") as stream:
                np.save(stream, vectors, allow_pickle=False)
            scratch.replace(paths[arm])
        write(proof, {"index": sha(raw), "vectors": {arm: sha(path) for arm, path in paths.items()}})
    sealed = read(proof)
    assert sealed["index"] == sha(raw)
    for arm, path in paths.items():
        assert sealed["vectors"][arm] == sha(path)
    return events, {arm: np.load(path, allow_pickle=False).astype(np.float32)
                    for arm, path in paths.items()}


def reciprocal(first, second, limit):
    votes = Counter()
    for ranking in (first, second):
        for rank, node in enumerate(ranking, 1):
            votes[node] += 1 / (60 + rank)
    return sorted(votes, key=lambda node: (-votes[node], node))[:limit]


def rank_domain(args, domain, rows, baseline, measure, encoder, pin):
    archive, questions = domain_config(args.dataset_dir, domain)
    target = args.output / domain.lower()
    ordered, dense_checksum = dense_bank(args.assets, domain)
    events, vector_banks = catalog(target, archive, domain, encoder, pin)
    nodes, keys = sorted(archive.transcript.by_node), sorted(questions)
    event_rows = defaultdict(list)
    positions = {node: offset for offset, node in enumerate(nodes)}
    for index, event in enumerate(events):
        event_rows[event.span.message.node].append(index)
    owners = np.asarray([positions[event.span.message.node] for event in events])
    non_event = set(nodes) - event_rows.keys()
    leading, _, query_vectors = bge_vectors(args.assets, domain, nodes, keys, questions)
    continuation = args.assets / "groupmem-bge-segments-20261210" / domain.lower()
    prior = read(continuation / "index.json")
    for path, digest in (("offsets.json", "offsets_sha256"), ("continuations.npy", "vectors_sha256")):
        assert sha(continuation / path) == prior[digest]
    assert prior["source_blob"] == CORPORA[domain][0] and prior["model"] == pin["model_hash"]
    continuation_owners = [positions[node] for node, _, _ in read(continuation / "offsets.json")]
    suffixes = np.load(continuation / "continuations.npy", allow_pickle=False).astype(np.float32)
    body_scores = query_vectors @ leading.T
    suffix_scores = query_vectors @ suffixes.T
    event_scores = {arm: query_vectors @ vectors.T for arm, vectors in vector_banks.items()}
    resolver = ReviewSources(archive)
    results = {}
    for at, key in enumerate(keys):
        row = rows[key]
        prefix = row["evidence"]
        assert measure(prefix) == row["reader_tokens"]
        visible = {packet["node"] for packet in resolver.packets(prefix)} | set(row["opened"])
        dense = ordered[key]["complete"]
        assert len(dense) == len(set(dense)) and not visible.intersection(dense)
        ordinary = body_scores[at].copy()
        np.maximum.at(ordinary, continuation_owners, suffix_scores[at])
        hidden = visible | non_event
        banks = {"dense": dense, "event_messages": highest(nodes, ordinary, hidden)}
        for arm, scores in event_scores.items():
            matching = np.full(len(nodes), -np.inf, dtype=np.float32)
            np.maximum.at(matching, owners, scores[at])
            banks[arm] = highest(nodes, matching, hidden)
        banks["fused"] = reciprocal(dense, banks["event_keys"], max(CUTS))
        banks["event_key_spans"] = banks["event_keys"]
        offsets = {}
        for node in banks["event_key_spans"][:DEPTH]:
            best = max(event_rows[node], key=lambda offset: event_scores["event_keys"][at, offset])
            quote = events[best].span
            offsets[node] = [quote.start, quote.end]
        frame = results[key] = {}
        for arm, bank in banks.items():
            ranges = offsets if arm == "event_key_spans" else None
            context, selected, extra = reader_packet(prefix, bank[:DEPTH], archive, measure, ranges)
            assert context[:len(prefix)] == prefix and extra <= READ_TOKENS
            assert not visible.intersection(bank)
            frame[arm] = {"ranked": bank[:max(CUTS)], "packed": selected, "extra": extra}
    path = target / "rankings.json"
    write(path, results)
    write(target / "rankings-proof.json", {"baseline": sha(baseline), "rankings": sha(path),
                                           "dense": dense_checksum, "index": sha(target / "index.json"),
                                           "encoded": sha(target / "vectors.json"), "cases": len(results),
                                           "event_sources": len(event_rows)})
    print(domain, len(results), "ranked from", len(events), "events", flush=True)


def audit(args, rows, baseline):
    from measure import contains, literal_evidence

    rescue = read(args.assets / "groupmem-missing-update-probe-20261210/rescue-source-audit.json")
    assert rescue["baseline_sha256"] == sha(baseline)
    diagnostic = {item["case"]: set(item["appended"])
                  for cohort in rescue["cases"].values() for item in cohort}
    groups, details, manifests = {}, {}, {}
    for domain in args.domains:
        archive, cases = domain_config(args.dataset_dir, domain)
        target = args.output / domain.lower()
        proof = manifests[domain] = read(target / "rankings-proof.json")
        assert proof["baseline"] == sha(baseline) and proof["rankings"] == sha(target / "rankings.json")
        assert proof["index"] == sha(target / "index.json") and proof["encoded"] == sha(target / "vectors.json")
        ranked = read(target / "rankings.json")
        assert ranked.keys() == cases.keys()
        index = read(target / "index.json")["events"]
        event_ranges = defaultdict(list)
        for node, left, right, *_ in index:
            event_ranges[node].append((left, right))
        tasks = {key: (domain, {"answer": case.answer, "question": case.query.partition(": ")[2]})
                 for key, case in cases.items()}
        refs = literal_evidence(archive, cases, tasks)
        for key in cases:
            row, paths = rows[key], refs[key]
            source_matches = set().union(*paths.values())
            seen = contains(row["evidence"], paths)
            labels = ["all", row["category"]]
            if source_matches and not seen:
                labels.append("missing_phrase")
                if not row["correct"]:
                    labels.append("miss_with_missing_phrase")
            if key in diagnostic:
                labels.append("diagnostic_rescues")
            counters = [groups.setdefault(label, Counter()) for label in labels]
            event_matches = source_matches & event_ranges.keys()
            matching_excerpt = not seen and contains(
                [render_selection(archive, node, bounds)[1]
                 for node in sorted(event_matches) for bounds in event_ranges[node]], paths
            )
            for stats in counters:
                stats.update(cases=1, available_in_event_index=not seen and bool(event_matches),
                             phrase_present_in_event_excerpt=matching_excerpt,
                             diagnostic_source_in_event_index=bool(diagnostic.get(key, set()) & event_ranges.keys()))
            actual = details[key] = {"groups": labels, "new": {}, "diagnostic": {}}
            for arm in ARMS:
                result = ranked[key][arm]
                passages = []
                selected = {item["node"] for item in result["packed"]}
                for item in result["packed"]:
                    node, bounds = item["node"], item["range"]
                    if bounds is not None:
                        assert tuple(bounds) in event_ranges[node]
                    passages.append(render_selection(archive, node, bounds)[1])
                hit = not seen and contains(passages, paths)
                recovered = sorted(diagnostic.get(key, set()) & selected)
                actual["new"][arm] = hit
                actual["diagnostic"][arm] = recovered
                for stats in counters:
                    stats[f"{arm}_packed"] += hit
                    stats[f"{arm}_diagnostic_packed"] += bool(recovered)
                    stats[f"{arm}_tokens"] += result["extra"]
                    for cut in CUTS:
                        stats[f"{arm}_top{cut}"] += not seen and bool(source_matches & set(result["ranked"][:cut]))
            for arm in ARMS[1:]:
                hit, prior_hit = actual["new"][arm], actual["new"]["dense"]
                for stats in counters:
                    stats[f"{arm}_unique"] += hit and not prior_hit
                    stats[f"{arm}_missed_dense"] += prior_hit and not hit
        print(domain, len(cases), "audited", flush=True)
    suffix = "" if set(args.domains) == CORPORA.keys() else "-" + "-".join(sorted(manifests)).lower()
    write(args.output / f"offline-audit{suffix}.json",
          {"groups": groups, "cases": details, "manifests": manifests, "api_calls": 0})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("ranks", "audit"))
    parser.add_argument("--assets", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--dataset-dir", type=Path, required=True)
    parser.add_argument("--domains", nargs="+", choices=CORPORA, default=list(CORPORA))
    args = parser.parse_args()
    args.output.mkdir(exist_ok=True, parents=True)
    rows, baseline = base(args.assets)
    if args.mode == "ranks":
        encoder, _, pin = get_encoder(args.assets)
        count = fast_tokenizer(args.assets)
        for domain in args.domains:
            rank_domain(args, domain, rows, baseline, count, encoder, pin)
    else:
        sys.path.insert(0, str(args.assets / "groupmem-selection-fusion-20261208"))
        audit(args, rows, baseline)


if __name__ == "__main__":
    main()
