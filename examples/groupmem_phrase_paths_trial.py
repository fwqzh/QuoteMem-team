"""Compare verified source paths against the full MiniLM supplement offline."""

import argparse
from collections import Counter, defaultdict
from hashlib import sha256
import json
from pathlib import Path
import sys

from examples.groupmem import CORPORA, verified
from examples.groupmem_claim_review import ReviewSources
from examples.groupmem_episode_index import EpisodeIndex
from examples.groupmem_local_evidence_answer_trial import count_passages, extend
from examples.groupmem_phrase_paths import PhrasePaths, source_keys
from examples.groupmem_topic_time_trial import read, unique


PATH_BUDGET = 800
MAX_PATHS = 2
STAGES = ("prepare", "audit")


def sha(path):
    return sha256(path.read_bytes()).hexdigest()


def freeze(path, data):
    payload = json.dumps(data, indent=2, ensure_ascii=False, sort_keys=True) + "\n"
    if path.exists():
        assert path.read_text() == payload, path
    else:
        path.write_text(payload)


def packet(prefix, ranked, baseline_ids, archive, visible, count):
    """Place complete linked paths first while reserving room for ordinary results."""
    added, paths = [], []
    for path in ranked:
        fresh = [node for node in path.nodes if node not in visible]
        if not fresh or set(fresh).issubset(added):
            continue
        proposed = unique(added, fresh, count=10)
        preview = extend(prefix, proposed, archive, count)
        if preview["new_nodes"] == proposed and preview["extra_tokens"] <= PATH_BUDGET:
            added = proposed
            paths.append(path)
        if len(paths) == MAX_PATHS:
            break
    result = extend(prefix, unique(added, baseline_ids, count=len(added) + len(baseline_ids)), archive, count)
    assert result["new_nodes"][:len(added)] == added
    return result, paths


def tasks_for(domain):
    entries = {}
    for kind, fingerprint in CORPORA[domain][1].items():
        path = Path("groupmem-source/questions") / domain / f"{kind}.jsonl"
        for line in verified(path, fingerprint).splitlines():
            if line.strip():
                item = json.loads(line)
                entries[f"{domain.lower()}/{item['id']}"] = domain.lower(), item
    return entries


def transcript(domain):
    path = Path("groupmem-source/data/final") / domain / f"synthetic_domain_channels_rolevariants_{domain}.json"
    return EpisodeIndex(json.loads(verified(path, CORPORA[domain][0])), declared=True)


def prepare(assets, output, base):
    from paired import load

    counter_input = assets / "groupmem-main-52e2c3d-full-20261208/tokenizer.zip"
    counter_module = load("phrase_path_tokenizer", assets / "groupmem-conversation-windows-20261205/prepare.py")
    measure = counter_module.counter(counter_input)

    def count(passages):
        return count_passages(measure, passages)

    traces = {}
    for domain in sorted(CORPORA):
        archive = transcript(domain)
        router = PhrasePaths(archive.transcript)
        resolver = ReviewSources(archive)
        queries = {case: item["question"] for case, (_, item) in tasks_for(domain).items()}
        rows = {}
        for case, question in sorted(queries.items()):
            row = base[case]
            ids = row["supplement"]
            evidence = row["evidence"]
            prefix = evidence[:-len(ids)] if ids else evidence
            restored = extend(prefix, ids, archive, count)
            assert restored["context"] == evidence and restored["extra_tokens"] == row["supplement_tokens"]
            shown = defaultdict(list)
            for part in resolver.packets(prefix):
                shown[part["node"]].append(part["body"])
            visible = {node: "\n".join(parts) for node, parts in shown.items()}
            paths = router.rank(question, visible, row["opened"])
            found, selected = packet(prefix, paths, ids, archive, visible, count)
            rows[case] = {
                "prefix": len(prefix), "context": found["context"][len(prefix):],
                "nodes": found["new_nodes"], "tokens": found["extra_tokens"],
                "paths": [{"nodes": path.nodes, "links": path.links} for path in selected],
            }
        path = output / f"{domain.lower()}-packets.json"
        freeze(path, rows)
        traces[path.name] = sha(path)
        print(f"{domain}: sealed {len(rows)} cases with {len(router.by_phrase):,} indexed phrases.", flush=True)
    freeze(output / "packets.json", traces)


def audit(output, base):
    from measure import contains, literal_evidence, pair_metrics

    counts = defaultdict(Counter)
    checks = defaultdict(list)
    for file, fingerprint in read(output / "packets.json").items():
        path = output / file
        assert sha(path) == fingerprint
        domain = file.split("-")[0].title()
        tasks = tasks_for(domain)
        archive = transcript(domain)
        queries = literal_evidence(archive, tasks, tasks)
        packets = read(path)
        resolver = ReviewSources(archive)
        originals = archive.transcript.by_node
        assert tasks.keys() == packets.keys()
        for case, packet in packets.items():
            row = base[case]
            scope = "target" if row["category"] in ("multi_hop", "knowledge_update") else "other"
            prefix = row["evidence"][:packet["prefix"]]
            old = row["evidence"][packet["prefix"]:]
            new = packet["context"]
            assert len(new) == len(set(packet["nodes"])) == len(packet["nodes"]) <= 10
            for node, passage in zip(packet["nodes"], new, strict=True):
                assert passage == originals[node].render() or passage.startswith(originals[node].render() + "\nConversation phase: ")
            assert set(packet["nodes"]).isdisjoint(row["opened"])
            assert 0 <= packet["tokens"] <= 1600
            visible = defaultdict(list)
            for part in resolver.packets(prefix):
                visible[part["node"]].append(part["body"])
            allowed = set(visible) | set(packet["nodes"])
            for chain in packet["paths"]:
                nodes, links = chain["nodes"], chain["links"]
                assert len(links) == len(nodes) - 1 and len(nodes) == len(set(nodes)) <= 3
                assert set(nodes) <= allowed
                for source, target, link in zip(nodes[:-1], nodes[1:], links, strict=True):
                    if link == "reply":
                        a, b = sorted((originals[source], originals[target]), key=lambda item: (item.time, item.node))
                        assert a.channel == b.channel and b.parent == a.node
                    else:
                        phrase = tuple(link.split())
                        text = "\n".join(visible[source]) if source in visible else originals[source].text
                        assert phrase in set(source_keys(text)) and phrase in set(source_keys(originals[target].text))
            for group in ("all", scope, row["category"]):
                counts[group]["n"] += 1
                counts[group]["context_changed"] += new != old
                counts[group]["tokens_old"] += row["supplement_tokens"]
                counts[group]["tokens_new"] += packet["tokens"]
                counts[group]["has_verified_path"] += bool(packet["paths"])
                clues = queries[case]
                if not clues or contains(prefix, clues):
                    continue
                for cohort in ("all", "previous_correct" if row["correct"] else "previous_miss"):
                    checks[group, cohort].append((contains(old, clues), contains(new, clues)))
    result = {group: {**totals, "literal": {
                      cohort: {"n": len(pairs), "minilm": sum(a for a, _ in pairs), "path": sum(b for _, b in pairs),
                               **pair_metrics(pairs)} for (name, cohort), pairs in checks.items() if name == group}}
              for group, totals in counts.items()}
    freeze(output / "audit.json", result)
    print(json.dumps({group: result[group] for group in ("all", "target", "multi_hop", "knowledge_update")}, indent=2))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=STAGES)
    parser.add_argument("--assets", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    assets, output = args.assets.resolve(), args.output.resolve()
    sys.path.insert(0, str(assets / "groupmem-selection-fusion-20261208"))
    sys.path.insert(0, str(assets / "groupmem-scoped-followup-20261208"))
    prior = assets / "groupmem-minilm-full-20261210/full"
    source = prior / "pairs.jsonl"
    assert sha(source) == read(prior / "audit.json")["file_hashes"]["pairs.jsonl"]
    rows = [json.loads(line) for line in source.read_text().splitlines()]
    base = {row["case"]: row for row in rows}
    assert len(base) == len(rows) == 715
    output.mkdir(parents=True, exist_ok=True)
    protocol = {"replay": sha(source), "algorithm_files": {
        str(file): sha(file) for file in (Path(__file__), Path("examples/groupmem_phrase_paths.py"))},
        "whole_path_token_limit": PATH_BUDGET, "max_paths": MAX_PATHS,
        "answer_api_calls": 0,
        "paid_trial_gate": "five net new literal hits on previous multi-hop or knowledge-update misses"}
    freeze(output / "protocol.json", protocol)
    if args.stage == "prepare":
        prepare(assets, output, base)
    else:
        audit(output, base)


if __name__ == "__main__":
    main()
