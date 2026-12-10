"""Compare listwise evidence reranking on one fixed pool of original messages."""

import argparse
from collections import Counter
from importlib.util import module_from_spec, spec_from_file_location
from itertools import zip_longest
import json
from math import isfinite
from pathlib import Path
from random import Random
import sys
from time import perf_counter

from examples.groupmem import CORPORA
from examples.groupmem_bge_segments import reader_packet
from examples.groupmem_claim_review import ReviewSources
from examples.groupmem_evidence_routes_trial import base, domain_config, read, sha, write
from examples.groupmem_reader_coverage_trial import fast_tokenizer
from examples.groupmem_relation_ranker_trial import fusion
from examples.groupmem_updates import update_query


REVISION = "1d19fe38ae4e6658221479747c1152d6136dd6ab"
MODEL_SHA = {
    "rerank.py": "32c7f1a19565565853ab8de4f4dd2fb25ef289ba13987686e666f0ffd4940342",
    "config.json": "d2ef3c39674159f39417f0e5c80d1b2981e52cd5d95c11372b5d1950aa00034a",
    "tokenizer_config.json": "6393f55ff4049d3de786dede13a37b8edfdbf13f875156b9792993d2108fc2a9",
    "tokenizer.json": "4e95945ab0cef486709f760b81efcc7a6e75747f9165d13ead29159737455803",
    "projector.safetensors": "20b8d39269d5f1fc6e2bcb0b2412fd2ebba61bf5aceb44d4f5f69ae41a299e9c",
    "model.safetensors": "f946fde81e39405f6eeaf3f2c2d39aff683ead6841fa84c6f958dd496c28aab8",
}
POOLS = "groupmem-revision-discourse-joint-20261210"
SIZE = 48
DEPTH = 26
SEED = 2026121053
DOCUMENT_CHARS = 1400
ARMS = ("prior", "forward", "reverse", "two_orders", "fused_prior")


def fixed_pool(*rankings, limit=SIZE):
    """Protect up to one candidate per retrieval route per round."""
    nodes = dict.fromkeys(node for row in zip_longest(*rankings) for node in row if node is not None)
    shortlist = set(list(nodes)[:limit])
    return [node for node in fusion(*rankings) if node in shortlist]


def order_results(nodes, rows):
    """Recover a complete ranking with source IDs independent of presentation order."""
    results = {}
    for row in rows:
        index, score = row["index"], row["relevance_score"]
        if (type(index) is not int or not 0 <= index < len(nodes)
                or index in results or not isfinite(score)):
            raise ValueError("Invalid listwise score or source position")
        results[index] = score
    if len(results) != len(nodes):
        raise ValueError("Incomplete listwise result")
    return [nodes[index] for index in sorted(results, key=lambda index: (-results[index], nodes[index]))]


def format_document(archive, node):
    message = archive.transcript.by_node[node]
    scope = archive.episodes[archive.membership[node]]
    return (
        f"{message.channel} | {scope.phase} | {scope.topic} | {message.author} "
        f"({message.role}) | {message.timestamp}\n{message.text[:DOCUMENT_CHARS]}"
    )


def load_model(path):
    for filename, expected in MODEL_SHA.items():
        if sha(path / filename) != expected:
            raise ValueError(f"Local model artifact {filename} differs from its pinned revision")
    spec = spec_from_file_location("jina_published_mlx", path / "rerank.py")
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    engine = module.MLXReranker(str(path), str(path / "projector.safetensors"))
    return engine


def score_order(engine, query, nodes, documents):
    return order_results(nodes, engine.rerank(query, [documents[node] for node in nodes]))


def build_plan(args):
    rows, baseline = base(args.assets)
    pool_root = args.assets / POOLS
    packet_file = pool_root / "packets.json"
    seal = read(pool_root / "seal.json")
    if seal["baseline"] != sha(baseline) or seal["packets"] != sha(packet_file):
        raise ValueError("The comparison bank does not match its saved seal")
    banks = read(packet_file)
    if banks.keys() != rows.keys():
        raise ValueError("The candidate bank has incomplete benchmark coverage")
    diagnostic = set(read(pool_root / "audit.json")["cases"])
    profiles, cases = {}, {}
    for domain in CORPORA:
        _, domain_cases = domain_config(args.dataset_dir, domain)
        cases.update(domain_cases)
        for key, case in domain_cases.items():
            profiles.setdefault(case.category, []).append(key)
    assert len(diagnostic) == 68 and cases.keys() == rows.keys() and diagnostic <= cases.keys()
    sample = Random(SEED)
    blind = {key for group in sorted(profiles)
             for key in sample.sample(sorted(set(profiles[group]) - diagnostic), 8)}
    roster = cases if args.full else diagnostic | blind
    chosen = {}
    for key in sorted(roster):
        item = banks[key]
        query = cases[key].query.partition(": ")[2]
        ranks = [item[name]["ranked"] for name in ("event", "dense")]
        if update_query(query):
            ranks.append(item["revision_joint"]["ranked"])
        chosen[key] = {"pool": fixed_pool(*ranks), "event": ranks[0][:DEPTH],
                       "cohort": "diagnostic" if key in diagnostic else "stratified" if key in blind else "remaining"}
    write(args.output / "plan.json", {"selected": chosen, "source": sha(packet_file), "baseline": sha(baseline),
                                      "revision": REVISION, "model": MODEL_SHA, "size": SIZE, "seed": SEED,
                                      "packing_depth": DEPTH, "body_chars": DOCUMENT_CHARS})
    print(f"Plan sealed on {len(chosen)} cases.", flush=True)


def rank(args):
    plan_file = args.output / "plan.json"
    plan = read(plan_file)
    rows, baseline = base(args.assets)
    if plan["baseline"] != sha(baseline) or plan["model"] != MODEL_SHA:
        raise ValueError("Ranking plan input mismatch")
    model = load_model((args.output / "model").resolve())
    measure = fast_tokenizer(args.assets)
    for domain in CORPORA:
        archive, cases = domain_config(args.dataset_dir, domain)
        path = args.output / f"{domain.lower()}-ranks.json"
        proof = args.output / f"{domain.lower()}-seal.json"
        if proof.exists():
            assert read(proof) == {"plan": sha(plan_file), "rankings": sha(path)}
            continue
        keys = sorted(cases.keys() & plan["selected"].keys())
        result = {}
        checkpoints = args.output / "ranks" / domain.lower()
        checkpoints.mkdir(parents=True, exist_ok=True)
        plan_sha = sha(plan_file)
        started = perf_counter()
        for key in keys:
            checkpoint = checkpoints / f"{cases[key].case_id}.json"
            if checkpoint.exists():
                record = read(checkpoint)
                if record["plan"] != plan_sha or record["case"] != key:
                    raise ValueError("The saved score has different inputs")
                result[key] = record["arms"]
                continue
            case = cases[key]
            prefix = rows[key]["evidence"]
            assert measure(prefix) == rows[key]["reader_tokens"]
            entry = plan["selected"][key]
            prior = entry["pool"]
            query = f"{case.query.partition(': ')[2]} (Asking user: {case.asker})"
            documents = {node: format_document(archive, node) for node in prior}
            forward = score_order(model, query, prior, documents)
            reverse = score_order(model, query, prior[::-1], documents)
            two_orders = fusion(forward, reverse)
            banks = {"prior": prior, "forward": forward, "reverse": reverse, "two_orders": two_orders,
                     "fused_prior": fusion(prior, two_orders), "event_control": entry["event"]}
            item = result[key] = {}
            for name, bank in banks.items():
                context, packed, extra = reader_packet(prefix, bank[:DEPTH], archive, measure)
                assert context[:len(prefix)] == prefix
                item[name] = {"ranking": bank, "packed": [row["node"] for row in packed], "extra": extra}
            record = {"plan": plan_sha, "case": key, "arms": item}
            scratch = checkpoint.with_suffix(".tmp")
            scratch.write_text(json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n")
            scratch.replace(checkpoint)
            if len(result) % 5 == 0:
                print(domain, len(result), "/", len(keys), round(perf_counter() - started, 1), "s", flush=True)
        write(path, result)
        write(proof, {"plan": sha(plan_file), "rankings": sha(path)})
        print(domain, len(result), "cases sealed.", flush=True)


def audit(args):
    from measure import contains, literal_evidence

    plan_file = args.output / "plan.json"
    plan = read(plan_file)
    rows, baseline = base(args.assets)
    assert plan["baseline"] == sha(baseline)
    details, summary = {}, {}
    for domain in CORPORA:
        archive, cases = domain_config(args.dataset_dir, domain)
        path = args.output / f"{domain.lower()}-ranks.json"
        proof = read(args.output / f"{domain.lower()}-seal.json")
        assert proof == {"plan": sha(plan_file), "rankings": sha(path)}
        ranked = read(path)
        assert ranked.keys() == cases.keys() & plan["selected"].keys()
        tasks = {key: (domain, {"question": cases[key].query.partition(": ")[2], "answer": cases[key].answer})
                 for key in ranked}
        refs = literal_evidence(archive, ranked, tasks)
        for key, arms in ranked.items():
            plan_case = plan["selected"][key]
            assert arms["prior"]["ranking"] == plan_case["pool"] and arms["event_control"]["ranking"] == plan_case["event"]
            assert all(set(arms[label]["ranking"]) == set(plan_case["pool"]) for label in ARMS)
            matching = set().union(*refs[key].values())
            new = bool(matching) and not contains(rows[key]["evidence"], refs[key])
            stats = summary.setdefault(plan_case["cohort"], Counter())
            stats.update(cases=1, proof_eligible=new, prior_errors=not rows[key]["correct"],
                         pool_match=new and bool(matching.intersection(plan_case["pool"])))
            row = details[key] = {"eligible": new, "matched": sorted(matching)}
            pool = plan_case["pool"]
            stats["truncated_documents"] += sum(
                len(archive.transcript.by_node[node].text) > DOCUMENT_CHARS for node in pool
            )
            stats["ranked_documents"] += len(pool)
            prior_hit = new and bool(matching.intersection(arms["prior"]["packed"]))
            event_hit = new and bool(matching.intersection(arms["event_control"]["packed"]))
            for label, value in arms.items():
                bank = value["ranking"]
                hit = new and bool(matching.intersection(value["packed"]))
                row[label] = hit
                stats[f"{label}_top10"] += new and bool(matching.intersection(bank[:10]))
                stats[f"{label}_top26"] += new and bool(matching.intersection(bank[:DEPTH]))
                stats[f"{label}_packed"] += hit
                stats[f"{label}_pack_changes"] += value["packed"] != arms["prior"]["packed"]
                stats[f"{label}_gain_vs_prior"] += hit and not prior_hit
                stats[f"{label}_loss_vs_prior"] += prior_hit and not hit
                stats[f"{label}_gain_vs_event"] += hit and not event_hit
                stats[f"{label}_loss_vs_event"] += event_hit and not hit
            stats["different_order_top1"] += arms["forward"]["ranking"][0] != arms["reverse"]["ranking"][0]
            stats["different_order_top10"] += set(arms["forward"]["ranking"][:10]) != set(arms["reverse"]["ranking"][:10])
        print(domain, len(ranked), "audited", flush=True)
    assert details.keys() == plan["selected"].keys()
    write(args.output / "audit.json", {"groups": summary, "cases": details, "plan": sha(plan_file), "api_calls": 0})
    for group, stats in summary.items():
        print(group, dict(stats), flush=True)



def pool_audit(args):
    """Compare whether a scoped-topic lane makes more original evidence reachable."""
    from measure import contains, literal_evidence

    plan_file = args.output / "plan.json"
    plan = read(plan_file)
    rows, baseline = base(args.assets)
    archive = args.assets / POOLS / "packets.json"
    if plan["baseline"] != sha(baseline) or plan["source"] != sha(archive):
        raise ValueError("The ranking plan does not match the archives")
    banks = read(archive)
    topic_root = args.assets / "groupmem-topic-time-20261210"
    topic_audit = read(topic_root / "audit.json")
    summary, details = {}, {}
    for domain in CORPORA:
        corpus, cases = domain_config(args.dataset_dir, domain)
        resolver = ReviewSources(corpus)
        topic_path = topic_root / f"{domain.lower()}-ranks.json"
        if topic_audit["ranking_hashes"][domain.lower()] != sha(topic_path):
            raise ValueError("Earlier topic rankings failed their checksum")
        topics = read(topic_path)
        shared = cases.keys() & topics.keys() & plan["selected"].keys()
        tasks = {key: (domain, {"question": cases[key].query.partition(": ")[2], "answer": cases[key].answer})
                 for key in shared}
        refs = literal_evidence(corpus, shared, tasks)
        for key in sorted(shared):
            source = rows[key]
            choice = plan["selected"][key]
            prior = choice["pool"]
            seen = set(source["opened"])
            seen.update(packet["node"] for packet in resolver.packets(source["evidence"]))
            scoped = [node for node in topics[key]["opened"]["ranks"]["topic"] if node not in seen]
            base_lanes = [banks[key][label]["ranked"] for label in ("event", "dense")]
            if update_query(tasks[key][1]["question"]):
                base_lanes.append(banks[key]["revision_joint"]["ranked"])
            assert fixed_pool(*base_lanes) == prior
            with_topic = fixed_pool(*base_lanes, scoped)
            matching = set().union(*refs[key].values())
            eligible = bool(matching) and not contains(source["evidence"], refs[key])
            tally = summary.setdefault(choice["cohort"], Counter())
            tally.update(cases=1, eligible=eligible)
            result = details[key] = {"eligible": eligible}
            for label, lane in (("prior", prior), ("with_topic", with_topic)):
                tally[f"{label}_top26"] += eligible and bool(matching.intersection(lane[:DEPTH]))
                result[label] = eligible and bool(matching.intersection(lane))
                tally[label] += result[label]
            tally["topic_only"] += result["with_topic"] and not result["prior"]
            tally["prior_only"] += result["prior"] and not result["with_topic"]
    write(args.output / "pool-audit.json", {"groups": summary, "cases": details, "plan": sha(plan_file),
                                           "topic_audit": sha(topic_root / "audit.json"), "api_calls": 0})
    for group, tally in summary.items():
        print(group, dict(tally), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=("plan", "rank", "audit", "audit-pool"))
    parser.add_argument("--dataset-dir", type=Path, required=True)
    parser.add_argument("--assets", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--full", action="store_true", help="Plan a replay of all 715 cases")
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    if args.stage == "plan":
        build_plan(args)
    elif args.stage == "rank":
        rank(args)
    else:
        sys.path.insert(0, str(args.assets / "groupmem-selection-fusion-20261208"))
        operations = {"audit": audit, "audit-pool": pool_audit}
        operations[args.stage](args)


if __name__ == "__main__":
    main()
