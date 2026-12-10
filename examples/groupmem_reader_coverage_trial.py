"""Compare deeper local reranking and aspect coverage at a fixed reader budget."""

import argparse
from collections import Counter, defaultdict
from functools import lru_cache
from importlib.util import module_from_spec, spec_from_file_location
from math import isfinite
from pathlib import Path
from statistics import mean
import sys
from time import perf_counter
from zipfile import ZipFile

from examples.groupmem import CORPORA
from examples.groupmem_bge_segments import READ_SOURCES, READ_TOKENS, reader_packet, render_selection
from examples.groupmem_claim_review import ReviewSources
from examples.groupmem_evidence_routes_trial import base, domain_config, read, sha, tokenizer, write
from examples.groupmem_source_spans import facets
from quotemem_team.search import terms
from quotemem_team.store import digest


NARROW = 26
WIDE = 240
ARMS = ("dense", "narrow", "wide", "coverage")
TOKENIZER_SHA256 = "e7310d1dafe0a86d8a5629fe78a7c763760f651db9b8682718a1781dcd6fe495"


def fast_tokenizer(assets):
    from tokenizers import Tokenizer

    path = assets / "groupmem-main-52e2c3d-full-20261208/tokenizer.zip"
    if sha(path) != TOKENIZER_SHA256:
        return tokenizer(assets)
    with ZipFile(path) as archive:
        model = Tokenizer.from_str(archive.read("deepseek_v4_tokenizer/tokenizer.json").decode())

    @lru_cache(maxsize=8192)
    def count(fragment):
        return len(model.encode(fragment, add_special_tokens=False).ids)

    def measure(passages):
        if not passages:
            return 0
        # The pinned pre-tokenizer isolates the digits in every passage label.
        # The chunk between labels keeps its original boundary punctuation and whitespace.
        fragments = ["["]
        for number, text in enumerate(passages, 1):
            fragments.append(str(number))
            fragments.append("] " + text + ("\n\n[" if number < len(passages) else ""))
        return sum(map(count, fragments))

    return measure


def sparse_rank(index, question, bank):
    query = facets(question)[0]
    weights = index.term_weights
    lexical = {node: sum(weights[word] for word in sorted(index.by_node[node].words & query)) *
               index.length_weights[node] for node in bank}
    positions = {node: number for number, node in enumerate(bank)}
    sparse = {node: number for number, node in enumerate(sorted(bank, key=lambda node: -lexical[node]))
              if lexical[node]}
    return sorted(bank, key=lambda node: -(1 / (20 + positions[node]) +
                                            (1 / (20 + sparse[node]) if node in sparse else 0)))


def minilm(assets):
    rerank = assets / "groupmem-evidence-paths-20261205"
    pin = read(assets / "groupmem-deep-rerank-20261208/minilm-protocol.json")["engine"]
    files = {"offline.py": pin["wrapper_hash"], "model/model_qint8_arm64.onnx": pin["checkpoint_hash"],
             "model/tokenizer.json": pin["tokenizer_hash"]}
    if any(sha(rerank / name) != fingerprint for name, fingerprint in files.items()):
        raise ValueError("The pinned MiniLM checkpoint, tokenizer or wrapper changed")
    spec = spec_from_file_location("reader_coverage_ranker", rerank / "offline.py")
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.LocalRerank(rerank / "model", 6), files


def covered_packet(prefix, question, order, archive, measure):
    """Allocate slots to relevant messages that add an undercovered question facet."""
    groups = facets(question)
    weights = archive.transcript.term_weights
    query = groups[0] & weights.keys()
    groups = [group & query for group in groups]
    groups = [group for group in groups if group]
    masses = [sum(weights[word] for word in sorted(group)) for group in groups]
    seen = Counter(word for passage in prefix for word in terms(passage) & query)
    index = archive.transcript.by_node
    matched = {node: index[node].words & query for node in order}
    ranks = {node: i for i, node in enumerate(order)}
    remaining = set(order)
    context, picked = list(prefix), []
    before = measure(prefix)
    while remaining and len(picked) < READ_SOURCES:
        remaining_mass = {word: weights[word] / (1 + seen[word]) for word in query}

        def priority(node):
            coverage = max((sum(remaining_mass[word] for word in sorted(group & matched[node])) / mass
                            for group, mass in zip(groups, masses, strict=True)), default=0)
            relevance = 20 / (20 + ranks[node])
            return -(relevance + 0.75 * coverage), ranks[node]

        node = min(remaining, key=priority)
        remaining.remove(node)
        rendered, _ = render_selection(archive, node)
        if measure([*context, rendered]) > before + READ_TOKENS:
            continue
        context.append(rendered)
        picked.append({"node": node, "range": None})
        seen.update(matched[node])
    return context, picked, measure(context) - before


def pack(args, baseline, baseline_file):
    engine, weights = minilm(args.assets) if args.reranker == "minilm" else (None, None)
    measure = fast_tokenizer(args.assets)
    write(args.output / "protocol.json", {
        "checkpoint": weights, "reranker": args.reranker, "baseline_sha256": sha(baseline_file), "code_sha256": sha(Path(__file__)),
        "narrow": NARROW, "wide": WIDE, "source_limit": READ_SOURCES, "added_token_limit": READ_TOKENS,
        "arms": ARMS, "api_calls": 0, "rank_sources": "complete BGE rankings excluding visible originals",
        "inputs": {name: sha(args.ranks / name.lower() / "ranks-audit.json") for name in CORPORA},
    })
    for domain in args.domains:
        target = args.output / domain.lower()
        target.mkdir(exist_ok=True)
        archive, questions = domain_config(args.dataset_dir, domain)
        resolver = ReviewSources(archive)
        folder = args.ranks / domain.lower()
        assert sha(folder / "ranks.json") == read(folder / "ranks-audit.json")["ranks_sha256"]
        inputs = read(folder / "ranks.json")
        assert inputs.keys() == questions.keys()
        started = perf_counter()
        for number, case in enumerate(sorted(questions), 1):
            path = target / f"{case.split('/')[1]}.json"
            if path.exists():
                continue
            prefix = baseline[case]["evidence"]
            visible = {item["node"] for item in resolver.packets(prefix)} | set(baseline[case]["opened"])
            bank = inputs[case]["complete"][:WIDE]
            assert len(set(bank)) == WIDE and not set(bank) & visible
            query = questions[case].query.partition(": ")[2]
            if engine:
                originals = archive.transcript.by_node
                by_length = sorted(bank, key=lambda node: len(originals[node].text))
                logits = engine.score(query, [originals[node].render() for node in by_length])
                assert all(isfinite(score) for score in logits)
                scores = dict(zip(by_length, logits, strict=True))
                narrow = sorted(bank[:NARROW], key=lambda node: -scores[node])
                wide = sorted(bank, key=lambda node: -scores[node])
            else:
                narrow = sparse_rank(archive.transcript, query, bank[:NARROW])
                wide = sparse_rank(archive.transcript, query, bank)
            packets = {
                "dense": reader_packet(prefix, inputs[case]["head"][:NARROW], archive, measure),
                "narrow": reader_packet(prefix, narrow, archive, measure),
                "wide": reader_packet(prefix, wide, archive, measure),
                "coverage": covered_packet(prefix, query, wide, archive, measure),
            }
            write(path, {
                "ranks": {"narrow": narrow, "wide": wide},
                "packets": {arm: {"nodes": [item["node"] for item in selected], "added_tokens": extra,
                                  "sha256": digest(context)}
                            for arm, (context, selected, extra) in packets.items()},
            })
            if number % 25 == 0 or number == len(questions):
                print(f"{domain} {number}/{len(questions)} packets in {perf_counter() - started:.1f}s.", flush=True)
        write(target / "seal.json", {path.name: sha(path) for path in sorted(target.glob("*.json"))
                                    if path.name != "seal.json"})


def audit(args, baseline, baseline_file):
    from measure import contains, literal_evidence, pair_metrics

    protocol_path = args.output / "protocol.json"
    protocol = read(protocol_path)
    assert protocol["baseline_sha256"] == sha(baseline_file)
    meter = tokenizer(args.assets)
    cells = defaultdict(list)
    seal_hashes = {}
    recovered = {}
    for domain in args.domains:
        archive, questions = domain_config(args.dataset_dir, domain)
        config = args.output / domain.lower()
        seal = config / "seal.json"
        seal_hashes[domain] = sha(seal)
        sources = read(seal)
        assert set(sources) == {f"{case.split('/')[1]}.json" for case in questions}
        folder = args.ranks / domain.lower()
        assert sha(folder / "ranks-audit.json") == protocol["inputs"][domain]
        assert sha(folder / "ranks.json") == read(folder / "ranks-audit.json")["ranks_sha256"]
        banks = read(folder / "ranks.json")
        tasks = {case: (domain, {"question": question.query.partition(": ")[2], "answer": question.answer})
                 for case, question in questions.items()}
        assert all(sha(config / name) == stamp for name, stamp in sources.items())
        clues = literal_evidence(archive, questions, tasks)
        for case in sorted(questions):
            path = config / f"{case.split('/')[1]}.json"
            item = read(path)
            prefix = baseline[case]["evidence"]
            bank = banks[case]["complete"][:WIDE]
            assert set(item["ranks"]["narrow"]) == set(bank[:NARROW])
            assert set(item["ranks"]["wide"]) == set(bank)
            visible = set()
            if clues[case]:
                visible = set().union(*clues[case].values())
            current = contains(prefix, clues[case])
            missed = not baseline[case]["correct"] and visible and not current
            results, tokens = {}, {}
            before = meter(prefix)
            assert before == baseline[case]["reader_tokens"]
            for arm, packet in item["packets"].items():
                nodes = packet["nodes"]
                eligible = banks[case]["head"][:NARROW] if arm == "dense" else (
                    bank[:NARROW] if arm == "narrow" else bank)
                assert len(nodes) == len(set(nodes)) <= READ_SOURCES and set(nodes) <= set(eligible)
                passages = [render_selection(archive, node)[0] for node in nodes]
                assert digest([*prefix, *passages]) == packet["sha256"]
                assert meter([*prefix, *passages]) - before == packet["added_tokens"] <= READ_TOKENS
                results[arm] = contains(passages, clues[case])
                tokens[arm] = packet["added_tokens"]
            assert set(results) == set(ARMS)
            cells["all"].append((results, tokens))
            if missed:
                cells["archival_clue_absent_from_old_reader"].append((results, tokens))
                if visible.intersection(bank):
                    cells["archival_clue_in_wide_bank"].append((results, tokens))
                if any(results.values()):
                    recovered[case] = {arm: sorted(visible.intersection(packet["nodes"]))
                                       for arm, packet in item["packets"].items()}
        print(f"Verified {domain}: {len(questions)} reconstructed packets per arm.", flush=True)
    report = {}
    for group, rows in cells.items():
        report[group] = {
            "n": len(rows),
            "literal_hits": {arm: sum(hits[arm] for hits, _ in rows) for arm in ARMS},
            "average_added_tokens": {arm: round(mean(tokens[arm] for _, tokens in rows), 1) for arm in ARMS},
            "wide_vs_narrow": pair_metrics([(hits["narrow"], hits["wide"]) for hits, _ in rows]),
            "coverage_vs_wide": pair_metrics([(hits["wide"], hits["coverage"]) for hits, _ in rows]),
        }
    result = {"groups": report, "api_calls": 0, "protocol_sha256": sha(protocol_path),
              "seal_sha256": seal_hashes, "recoveries": recovered}
    write(args.output / "audit.json", result)
    print(report, flush=True)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("mode", choices=("pack", "audit"))
    for name in ("assets", "dataset-dir", "ranks", "output"):
        cli.add_argument(f"--{name}", type=Path, required=True)
    cli.add_argument("--reranker", choices=("minilm", "sparse"), default="sparse")
    cli.add_argument("--domains", choices=list(CORPORA), nargs="+", default=list(CORPORA))
    args = cli.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    baseline, baseline_file = base(args.assets)
    if args.mode == "pack":
        pack(args, baseline, baseline_file)
    else:
        sys.path.insert(0, str(args.assets.resolve() / "groupmem-selection-fusion-20261208"))
        audit(args, baseline, baseline_file)


if __name__ == "__main__":
    main()
