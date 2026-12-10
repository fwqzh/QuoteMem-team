"""Compare a local encoder with pinned BGE vectors on identical GroupMemBench sources."""

import argparse
from collections import Counter, defaultdict
from importlib.util import module_from_spec, spec_from_file_location
from itertools import zip_longest
from pathlib import Path
import sys

import numpy as np
from tokenizers import Tokenizer

from examples.groupmem import CORPORA
from examples.groupmem_claim_review import ReviewSources
from examples.groupmem_evidence_routes_trial import base, domain_config, read, sha, tokenizer, write
from examples.groupmem_local_evidence_answer_trial import EXTRA_TOKENS, extend
from quotemem_team.store import digest


CUTS = (10, 26, 100, 240)
CHANNELS = ("bge", "contextual_bge", "qwen", "mixed")
READER_DEPTH = 26
QWEN_QUERY = (
    "Instruct: Given a question about a multi-person workplace conversation, "
    "retrieve archived messages that provide evidence to answer the question.\nQuery:"
)


def bge_assets(assets):
    root = assets / "groupmem-source-spans-20261205"
    manifest = read(root / "encode-protocol.json")
    model = root / "model"
    expected = {root / "encode.py": manifest["editor_sha256"],
                model / "model_quantized.onnx": manifest["model_hash"],
                model / "tokenizer.json": manifest["tokenizer_hash"]}
    if any(sha(path) != fingerprint for path, fingerprint in expected.items()):
        raise ValueError("The pinned BGE weights, loader or tokenizer changed")
    return root, model, manifest


def prepare(args):
    root, model, manifest = bge_assets(args.assets)
    tokenizer = Tokenizer.from_file(str(model / "tokenizer.json"))
    tokenizer.enable_truncation(max_length=112)
    for domain in args.domains:
        archive, cases = domain_config(args.dataset_dir, domain)
        target = args.output / domain.lower()
        target.mkdir(exist_ok=True)
        index = archive.transcript.by_node
        nodes = sorted(index)
        documents = {}
        for start in range(0, len(nodes), 512):
            keys = nodes[start:start+512]
            texts = [f"{index[node].channel}. {index[node].role}. {index[node].text}" for node in keys]
            encodings = tokenizer.encode_batch(texts)
            for node, text, encoding in zip(keys, texts, encodings, strict=True):
                end = max(right for _, right in encoding.offsets)
                documents[node] = text[:end] if encoding.overflowing else text
        write(target / "documents.json", documents)
        write(target / "queries.json", {case: QWEN_QUERY + item.query.partition(": ")[2]
                                        for case, item in sorted(cases.items())})
        write(target / "input-audit.json", {"source_blob": CORPORA[domain][0],
                                           "bge_manifest_sha256": sha(root / "encode-protocol.json"),
                                           "bge_tokenizer_sha256": manifest["tokenizer_hash"],
                                           "documents_sha256": sha(target / "documents.json"),
                                           "queries_sha256": sha(target / "queries.json"),
                                           "documents": len(documents), "queries": len(cases),
                                           "text": "shared source representation clipped to the BGE input span"})
        print(f"{domain}: sealed {len(documents)} full-domain source inputs and {len(cases)} queries.", flush=True)


def matrix(path, identifier, keys):
    audit = read(path / "embedding-audit.json")
    source = path / f"{identifier}.json"
    fingerprint = sha(source)
    if fingerprint != audit["inputs"][identifier] or sorted(read(source)) != keys:
        raise ValueError(f"Qwen {identifier} row order or source digest changed")
    rows = []
    expected_offset = 0
    for filename, meta in sorted(audit["vectors"][identifier].items()):
        shard = path / identifier / filename
        if sha(shard) != meta["sha256"] or int(shard.stem) != expected_offset:
            raise ValueError(f"Invalid vector shard {shard}")
        values = np.load(shard, allow_pickle=False).astype(np.float32)
        assert values.shape == (meta["rows"], audit["dimensions"]) and np.isfinite(values).all()
        rows.append(values)
        expected_offset += len(values)
    result = np.concatenate(rows, axis=0)
    assert len(keys) == len(result) == expected_offset
    norms = np.linalg.norm(result, axis=1, keepdims=True)
    assert np.all((norms > 0.999) & (norms < 1.001))
    return result / norms


def bge_vectors(assets, domain, nodes, keys, questions):
    root, model, _ = bge_assets(assets)
    folder = root / "embeddings" / domain
    contextual = assets / "groupmem-contextual-index-20261207" / f"bge-{domain.lower()}"
    provenance = read(contextual / "complete.json")
    if read(folder / "ids.json") != nodes:
        raise ValueError(f"Original BGE source row order changed for {domain}")
    ordinary_rows, contextual_rows = [], []
    for name, metadata in sorted(provenance["shards"].items()):
        for directory, fingerprint, rows in (
            (folder, metadata["baseline_sha256"], ordinary_rows),
            (contextual, metadata["sha256"], contextual_rows),
        ):
            shard = directory / name
            if sha(shard) != fingerprint:
                raise ValueError(f"The pinned BGE source vectors changed at {shard}")
            vector = np.load(shard, allow_pickle=False)
            assert vector.shape == (metadata["rows"], 384) and np.isfinite(vector).all()
            rows.append(vector)
    documents = np.concatenate(ordinary_rows, axis=0).astype(np.float32)
    reply_documents = np.concatenate(contextual_rows, axis=0).astype(np.float32)
    assert len(documents) == len(reply_documents) == len(nodes)
    spec = spec_from_file_location("qwen_bge_control", root / "encode.py")
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    encoder = module.Embedder(model, 6)
    queries = encoder.encode([module.QUERY_PREFIX + questions[case].query.partition(": ")[2] for case in keys])
    return documents, reply_documents, queries


def highest(nodes, scores, visible):
    order = np.argsort(-scores, kind="stable")
    return [nodes[number] for number in order if nodes[number] not in visible][:CUTS[-1]]


def ranks(args, baseline):
    count = tokenizer(args.assets)
    for domain in args.domains:
        archive, questions = domain_config(args.dataset_dir, domain)
        nodes, keys = sorted(archive.transcript.by_node), sorted(questions)
        target = args.output / domain.lower()
        inputs = read(target / "input-audit.json")
        assert inputs["source_blob"] == CORPORA[domain][0]
        for name in ("documents", "queries"):
            assert sha(target / f"{name}.json") == inputs[f"{name}_sha256"]
        qwen_docs = matrix(target, "documents", nodes)
        qwen_queries = matrix(target, "queries", keys)
        bge_docs, bge_contextual, bge_queries = bge_vectors(args.assets, domain, nodes, keys, questions)
        scores = {"bge": bge_queries @ bge_docs.T, "contextual_bge": bge_queries @ bge_contextual.T,
                  "qwen": qwen_queries @ qwen_docs.T}
        resolver = ReviewSources(archive)
        result, reader = {}, {}
        for offset, case in enumerate(keys):
            row = baseline[case]
            visible = {item["node"] for item in resolver.packets(row["evidence"])} | set(row["opened"])
            ranked = {name: highest(nodes, order[offset], visible) for name, order in scores.items()}
            combined = (node for pair in zip_longest(ranked["qwen"], ranked["bge"]) for node in pair if node is not None)
            ranked["mixed"] = list(dict.fromkeys(combined))[:CUTS[-1]]
            assert all(len(ids) == CUTS[-1] and not set(ids) & visible for ids in ranked.values())
            result[case] = ranked
            assert count(row["evidence"]) == row["reader_tokens"]
            reader[case] = {}
            for name, order in ranked.items():
                packet = extend(row["evidence"], order[:READER_DEPTH], archive, count)
                reader[case][name] = {"nodes": packet["new_nodes"], "extra_tokens": packet["extra_tokens"],
                                      "sha256": digest(packet["context"])}
        write(target / "ranks.json", result)
        write(target / "reader.json", reader)
        write(target / "rank-audit.json", {"sha256": sha(target / "ranks.json"), "n": len(questions),
                                          "query_inputs_sha256": inputs["queries_sha256"],
                                          "embedding_audit_sha256": sha(target / "embedding-audit.json"),
                                          "reader_sha256": sha(target / "reader.json")})
        print(f"{domain}: sealed exact full-domain rankings for {len(keys)} questions.", flush=True)


def audit(args, baseline, baseline_file):
    from measure import contains, literal_evidence, pair_metrics

    stages = read(args.assets / "groupmem-relation-index-20261210/stage-diagnostic.json")
    assert stages["full_run_sha256"] == sha(baseline_file)
    for domain in args.domains:
        target = args.output / domain.lower()
        orders = read(target / "ranks.json")
        frames = read(target / "reader.json")
        documents = read(target / "documents.json")
        provenance = read(target / "rank-audit.json")
        archive, questions = domain_config(args.dataset_dir, domain)
        assert orders.keys() == questions.keys() == frames.keys()
        assert sha(target / "ranks.json") == provenance["sha256"]
        assert sha(target / "reader.json") == provenance["reader_sha256"]
        tasks = {case: (domain, {"question": entry.query.partition(": ")[2], "answer": entry.answer})
                 for case, entry in questions.items()}
        refs = literal_evidence(archive, orders.keys(), tasks)
        groups = defaultdict(list)
        input_clues = defaultdict(Counter)
        for case, values in sorted(orders.items()):
            prior = baseline[case]
            references = refs[case]
            context_hits = {}
            for name, packet in frames[case].items():
                chosen = packet["nodes"]
                assert len(chosen) == len(set(chosen)) <= 10 and set(chosen) <= set(values[name][:READER_DEPTH])
                assert packet["extra_tokens"] <= EXTRA_TOKENS
                old = prior["evidence"]
                suffix = []
                for node in chosen:
                    message = archive.transcript.by_node[node]
                    rendered = message.render()
                    phase = archive.episodes[archive.membership[node]].phase
                    suffix.append(f"{rendered}\nConversation phase: {phase}" if phase else rendered)
                assert digest([*old, *suffix]) == packet["sha256"]
                context_hits[name] = contains(suffix, references)
            if not prior["correct"] and references and not contains(prior["evidence"], references):
                expected = set().union(*references.values())
                available = any(contains([documents[node]], {phrase})
                                for phrase, nodes in references.items() for node in nodes)
                input_clues["all"]["eligible"] += 1
                input_clues["all"]["visible_in_encoder_input"] += available
                hits = {name: {cut: bool(expected.intersection(values[name][:cut])) for cut in CUTS}
                        for name in CHANNELS}
                for name in CHANNELS:
                    hits[name]["reader"] = context_hits[name]
                groups["all"].append(hits)
                groups[prior["category"]].append(hits)
                if stages["cases"].get(case) == "outside_preview":
                    groups["outside_original_preview"].append(hits)
                    input_clues["outside_original_preview"]["eligible"] += 1
                    input_clues["outside_original_preview"]["visible_in_encoder_input"] += available
        result = {}
        for group, samples in groups.items():
            result[group] = {"n": len(samples)}
            for cut in (*CUTS, "reader"):
                result[group][str(cut)] = {
                    "counts": {name: sum(row[name][cut] for row in samples) for name in CHANNELS},
                    "qwen_vs_bge": pair_metrics([(row["bge"][cut], row["qwen"][cut]) for row in samples]),
                    "qwen_vs_contextual_bge": pair_metrics(
                        [(row["contextual_bge"][cut], row["qwen"][cut]) for row in samples]),
                    "mixed_vs_bge": pair_metrics([(row["bge"][cut], row["mixed"][cut]) for row in samples]),
                }
        write(target / "offline-audit.json", {"questions": len(questions), "archive_messages": len(archive.transcript.by_node),
                                             "frozen_reader_errors": sum(not baseline[case]["correct"] for case in questions),
                                             "results": result, "hosted_model_calls": 0})
        write(target / "source-span-audit.json", input_clues)
        print(domain, result.get("all", {}), flush=True)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("mode", choices=("prepare", "ranks", "audit"))
    cli.add_argument("--assets", type=Path, required=True)
    cli.add_argument("--dataset-dir", type=Path, required=True)
    cli.add_argument("--output", type=Path, required=True)
    cli.add_argument("--domains", choices=list(CORPORA), nargs="+", required=True)
    args = cli.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    if args.mode == "prepare":
        prepare(args)
    else:
        baseline, baseline_file = base(args.assets)
        sys.path.insert(0, str(args.assets.resolve() / "groupmem-selection-fusion-20261208"))
        if args.mode == "ranks":
            ranks(args, baseline)
        else:
            audit(args, baseline, baseline_file)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
