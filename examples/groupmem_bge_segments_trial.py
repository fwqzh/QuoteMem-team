"""Compare the archived leading BGE vector with complete source coverage."""

import argparse
from collections import defaultdict
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
import sys
from time import perf_counter

import numpy as np
from tokenizers import Tokenizer

from examples.groupmem import CORPORA
from examples.groupmem_bge_segments import (
    DIMENSIONS, OVERLAP, READ_TOKENS, TOKEN_LIMIT, continuations, encode_segments, reader_packet, render_selection,
)
from examples.groupmem_claim_review import ReviewSources
from examples.groupmem_evidence_routes_trial import base, domain_config, read, sha, tokenizer, write
from examples.groupmem_qwen_dense_trial import CUTS, READER_DEPTH, bge_assets, bge_vectors, highest
from quotemem_team.store import digest


READER_ARMS = ("head", "complete", "complete_span")


def get_encoder(assets):
    root, model, manifest = bge_assets(assets)
    spec = spec_from_file_location("continuation_bge", root / "encode.py")
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    lex = Tokenizer.from_file(str(model / "tokenizer.json"))
    lex.no_truncation()
    lex.no_padding()
    return module.Embedder(model, 6), lex, manifest


def index(args):
    encoder, lex, pin = get_encoder(args.assets)
    for domain in args.domains:
        target = args.output / domain.lower()
        target.mkdir(exist_ok=True)
        archive, _ = domain_config(args.dataset_dir, domain)
        source = archive.transcript.by_node
        nodes = sorted(source)
        manifest_file = target / "index.json"
        if manifest_file.exists():
            manifest = read(manifest_file)
            assert manifest["source_blob"] == CORPORA[domain][0] and manifest["model"] == pin["model_hash"]
            assert sha(target / "continuations.npy") == manifest["vectors_sha256"]
            assert sha(target / "offsets.json") == manifest["offsets_sha256"]
            print(f"{domain}: verified {manifest['windows']} existing continuation vectors.", flush=True)
            continue
        rows, offsets = [], []
        for node in nodes:
            pieces = continuations(lex, source[node])
            rows.extend(pieces)
            offsets.extend((node, span.start, span.end) for span in pieces)
        print(f"{domain}: {len(offsets)} continuations from {len({node for node, _, _ in offsets})} long originals.",
              flush=True)
        started = perf_counter()
        vectors = np.empty((len(rows), DIMENSIONS), dtype=np.float16)
        for start in range(0, len(rows), 1024):
            selected = rows[start:start + 1024]
            vectors[start:start + len(selected)] = encode_segments(encoder, selected)
            print(f"{domain}: indexed {start + len(selected)}/{len(rows)} continuations.", flush=True)
        scratch = target / "continuations.tmp"
        with scratch.open("wb") as output:
            np.save(output, vectors, allow_pickle=False)
        scratch.replace(target / "continuations.npy")
        write(target / "offsets.json", offsets)
        write(manifest_file, {"source_blob": CORPORA[domain][0], "model": pin["model_hash"],
                              "tokenizer": pin["tokenizer_hash"], "overlap": OVERLAP, "max_tokens": TOKEN_LIMIT,
                              "documents": len(source), "long_documents": len({node for node, _, _ in offsets}),
                              "windows": len(offsets), "seconds": round(perf_counter() - started, 3),
                              "vectors_sha256": sha(target / "continuations.npy"),
                              "offsets_sha256": sha(target / "offsets.json")})


def ranks(args, baseline):
    measure = tokenizer(args.assets)
    for domain in args.domains:
        target = args.output / domain.lower()
        manifest = read(target / "index.json")
        assert manifest["source_blob"] == CORPORA[domain][0]
        assert sha(target / "offsets.json") == manifest["offsets_sha256"]
        assert sha(target / "continuations.npy") == manifest["vectors_sha256"]
        archive, questions = domain_config(args.dataset_dir, domain)
        nodes, keys = sorted(archive.transcript.by_node), sorted(questions)
        leading, _, query_vectors = bge_vectors(args.assets, domain, nodes, keys, questions)
        offsets = read(target / "offsets.json")
        vectors = np.load(target / "continuations.npy", allow_pickle=False).astype(np.float32)
        assert vectors.shape == (len(offsets), DIMENSIONS) and np.isfinite(vectors).all()
        positions = {node: number for number, node in enumerate(nodes)}
        owners = np.array([positions[node] for node, _, _ in offsets], dtype=np.int64)
        by_node = defaultdict(list)
        for number, (node, left, right) in enumerate(offsets):
            assert 0 <= left < right <= len(archive.transcript.by_node[node].text)
            by_node[node].append(number)
        heads = query_vectors @ leading.T
        suffixes = query_vectors @ vectors.T
        resolver = ReviewSources(archive)
        ordered, reader = {}, {}
        for at, case in enumerate(keys):
            row = baseline[case]
            context = row["evidence"]
            visible = {item["node"] for item in resolver.packets(context)} | set(row["opened"])
            before, hits = heads[at], suffixes[at]
            scores = before.copy()
            np.maximum.at(scores, owners, hits)
            leading_ids = highest(nodes, before, visible)
            complete_ids = highest(nodes, scores, visible)
            winning_spans = {}
            for node in complete_ids[:READER_DEPTH]:
                choices = by_node.get(node)
                if choices:
                    winner = max(choices, key=lambda number: hits[number])
                    if hits[winner] > before[positions[node]]:
                        winning_spans[node] = offsets[winner][1:]
            ordered[case] = {"head": leading_ids, "complete": complete_ids}
            packed = reader[case] = {}
            unique = {}
            for arm, ids, ranges in (("head", leading_ids, None), ("complete", complete_ids, None),
                                     ("complete_span", complete_ids, winning_spans)):
                top = tuple(ids[:READER_DEPTH])
                signature = (top, tuple(sorted((node, tuple(bounds)) for node, bounds in (ranges or {}).items())))
                if signature not in unique:
                    result, selected, extra = reader_packet(context, top, archive, measure, ranges)
                    assert extra <= READ_TOKENS and all(item["node"] not in visible for item in selected)
                    unique[signature] = {"sources": selected, "extra_tokens": extra, "sha256": digest(result)}
                packed[arm] = unique[signature]
        write(target / "ranks.json", ordered)
        write(target / "readers.json", reader)
        write(target / "ranks-audit.json", {"questions": len(keys), "ranks_sha256": sha(target / "ranks.json"),
                                          "readers_sha256": sha(target / "readers.json"),
                                          "index_sha256": sha(target / "index.json")})
        print(f"{domain}: sealed rankings for {len(keys)} questions.", flush=True)


def audit(args, baseline, baseline_file):
    from measure import contains, literal_evidence, pair_metrics

    prior_stages = read(args.assets / "groupmem-relation-index-20261210/stage-diagnostic.json")
    assert prior_stages["full_run_sha256"] == sha(baseline_file)
    _, model, _ = bge_assets(args.assets)
    lex = Tokenizer.from_file(str(model / "tokenizer.json"))
    lex.enable_truncation(max_length=TOKEN_LIMIT)
    for domain in args.domains:
        target = args.output / domain.lower()
        proof = read(target / "ranks-audit.json")
        orders, readers = (read(target / filename) for filename in ("ranks.json", "readers.json"))
        assert sha(target / "ranks.json") == proof["ranks_sha256"]
        assert sha(target / "readers.json") == proof["readers_sha256"]
        assert sha(target / "index.json") == proof["index_sha256"]
        archived_spans = {tuple(item) for item in read(target / "offsets.json")}
        archived_by_node = defaultdict(list)
        for node, start, end in sorted(archived_spans):
            archived_by_node[node].append((start, end))
        archive, questions = domain_config(args.dataset_dir, domain)
        assert orders.keys() == readers.keys() == questions.keys()
        tasks = {case: (domain, {"question": question.query.partition(": ")[2], "answer": question.answer})
                 for case, question in questions.items()}
        refs = literal_evidence(archive, orders.keys(), tasks)
        groups = defaultdict(list)
        head_quotes = {}
        for case in sorted(orders):
            before = baseline[case]
            clues = refs[case]
            known = set().union(*clues.values())
            old = before["evidence"]
            observations = {}
            for arm in READER_ARMS:
                item = readers[case][arm]
                packed, quotes = [], []
                for selected in item["sources"]:
                    node, bounds = selected["node"], selected["range"]
                    if bounds:
                        assert (node, *bounds) in archived_spans
                    text, quote = render_selection(archive, node, bounds)
                    packed.append(text)
                    quotes.append(quote)
                assert digest([*old, *packed]) == item["sha256"]
                observations[arm] = contains(quotes, clues)
            if before["correct"] or not clues or contains(old, clues):
                continue
            hits = {str(cut): {arm: bool(known.intersection(ranks[:cut])) for arm, ranks in orders[case].items()}
                    for cut in CUTS}
            hits["reader"] = observations
            groups["all"].append(hits)
            groups[before["category"]].append(hits)
            if prior_stages["cases"].get(case) == "outside_preview":
                groups["outside_original_preview"].append(hits)
            for node in known - head_quotes.keys():
                message = archive.transcript.by_node[node]
                text = f"{message.channel}. {message.role}. {message.text}"
                end = max(right for _, right in lex.encode(text).offsets)
                head_quotes[node] = text[:end]
            visible_first = any(contains([head_quotes[node]], {phrase})
                                for phrase, nodes in clues.items() for node in nodes)
            visible_later = any(contains([archive.transcript.by_node[node].text[start:end]], {phrase})
                                for phrase, nodes in clues.items() for node in nodes
                                for start, end in archived_by_node[node])
            if not visible_first and visible_later:
                groups["only_in_continuation"].append(hits)
        counts = {}
        for group, rows in groups.items():
            counts[group] = {"n": len(rows)}
            for cut in (*map(str, CUTS), "reader"):
                names = rows[0][cut].keys()
                counts[group][cut] = {name: sum(row[cut][name] for row in rows) for name in names}
                counts[group][cut]["paired"] = pair_metrics(
                    [(row[cut]["head"], row[cut]["complete"]) for row in rows])
        result = {"questions": len(questions), "groups": counts, "api_calls": 0,
                  "ranks_audit_sha256": sha(target / "ranks-audit.json")}
        write(target / "offline-audit.json", result)
        print(domain, counts["all"], flush=True)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("mode", choices=("index", "ranks", "audit"))
    cli.add_argument("--assets", type=Path, required=True)
    cli.add_argument("--dataset-dir", type=Path, required=True)
    cli.add_argument("--output", type=Path, required=True)
    cli.add_argument("--domains", choices=list(CORPORA), nargs="+", required=True)
    args = cli.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    if args.mode == "index":
        index(args)
    else:
        baseline, baseline_file = base(args.assets)
        if args.mode == "ranks":
            ranks(args, baseline)
        else:
            sys.path.insert(0, str(args.assets.resolve() / "groupmem-selection-fusion-20261208"))
            audit(args, baseline, baseline_file)


if __name__ == "__main__":
    main()
