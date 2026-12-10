"""Audit two bounded follow-up retrieval policies on frozen GroupMemBench contexts."""

import argparse
from collections import Counter
from hashlib import sha256
from importlib.util import module_from_spec, spec_from_file_location
import json
from pathlib import Path
import sys

from examples.groupmem import CORPORA, questions, verified
from examples.groupmem_bridge_feedback import candidate_banks
from examples.groupmem_claim_review import ReviewSources
from examples.groupmem_episode_index import EpisodeIndex
from examples.groupmem_local_evidence_answer_trial import count_passages, extend
from examples.groupmem_phase_revisions import PhaseRevisions


ARMS = {"phases": ("linked", "topic"), "feedback": ("direct", "expanded", "mixed")}


def read(path):
    return json.loads(path.read_text())


def sha(path):
    return sha256(path.read_bytes()).hexdigest()


def write(destination, data):
    payload = json.dumps(data, ensure_ascii=False, sort_keys=True, indent=2) + "\n"
    if destination.exists():
        if destination.read_text() != payload:
            raise ValueError(f"Different contents already sealed at {destination}")
    else:
        destination.write_text(payload)


def base(assets):
    full = assets / "groupmem-minilm-full-20261210/full"
    pairs = full / "pairs.jsonl"
    if sha(pairs) != read(full / "audit.json")["file_hashes"][pairs.name]:
        raise ValueError("The original full replay failed its checksum")
    rows = {row["case"]: row for row in map(json.loads, pairs.read_text().splitlines())}
    assert len(rows) == 715 and sum(row["correct"] for row in rows.values()) == 475
    return rows, pairs


def tokenizer(assets):
    spec = spec_from_file_location("route_tokenizer", assets / "groupmem-conversation-windows-20261205/prepare.py")
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    measure = module.counter(assets / "groupmem-main-52e2c3d-full-20261208/tokenizer.zip")
    return lambda passages: count_passages(measure, passages)


def domain_config(dataset, domain):
    path = dataset / "data" / "final" / domain / f"synthetic_domain_channels_rolevariants_{domain}.json"
    archive = EpisodeIndex(json.loads(verified(path, CORPORA[domain][0])), declared=True)
    return archive, {f"{domain.lower()}/{case.case_id}": case for case in questions(dataset, domain, 0)}


def prepare(args, rows):
    count = tokenizer(args.assets)
    packets, roots = {}, {}
    for domain in CORPORA:
        archive, cases = domain_config(args.dataset_dir, domain)
        resolver = ReviewSources(archive)
        router = PhaseRevisions(archive) if args.policy == "phases" else None
        if router:
            roots[domain] = [{"original": scope, "successors": updates}
                             for scope, updates in sorted(router.families.items())]
        for key, case in cases.items():
            previous = rows[key]
            prefix = previous["evidence"]
            question = case.query.partition(": ")[2]
            opened = previous["opened"]
            item = packets[key] = {}
            route = router.route(question, opened) if router else None
            if router and route is None:
                continue
            assert count(prefix) == previous["reader_tokens"]
            seen = {entry["node"] for entry in resolver.packets(prefix)} | set(opened)
            if router:
                root, mode = route
                banks = router.candidates(question, root, seen)
                item.update(route=mode, root=root)
            else:
                banks, item["pivots"] = candidate_banks(archive.transcript, question, opened, seen)
            for label, ids in banks.items():
                assert not set(ids) & seen
                result = extend(prefix, ids, archive, count)
                assert result["context"][:len(prefix)] == prefix and result["extra_tokens"] <= 1600
                item[label] = {**result, "candidates": ids}
        print(domain, sum(bool(packets[key]) for key in cases), flush=True)
    assert rows.keys() == packets.keys()
    write(args.output / "packets.json", packets)
    if roots:
        write(args.output / "families.json", roots)


def audit(args, rows, baseline):
    from measure import contains, literal_evidence

    packet_file = args.output / "packets.json"
    packets = read(packet_file)
    assert packets.keys() == rows.keys()
    groups, details = {}, {}
    for domain in CORPORA:
        archive, cases = domain_config(args.dataset_dir, domain)
        stats = groups[domain] = Counter(total=len(cases))
        routed = {key for key in cases if packets[key]}
        tasks = {key: (domain, {"answer": entry.answer, "question": entry.query.partition(": ")[2]})
                 for key, entry in cases.items()}
        refs = literal_evidence(archive, routed, tasks)
        for key in sorted(routed):
            row, frame = rows[key], packets[key]
            paths = refs[key]
            prior = contains(row["evidence"], paths)
            stats["routed"] += 1
            stats["updates"] += row["category"] == "knowledge_update"
            stats["prior_error"] += not row["correct"]
            if args.policy == "feedback":
                stats["corroborated"] += bool(frame["pivots"])
            info = details[key] = {"prior_error": not row["correct"], "prior_visible": prior}
            for label in ARMS[args.policy]:
                added = frame[label]
                prefix_length = len(row["evidence"])
                assert added["context"][:prefix_length] == row["evidence"]
                node_hits = set(added["candidates"]) & set().union(*paths.values())
                direct = contains(added["context"][prefix_length:], paths)
                info[label] = {"contains": direct, "candidates": sorted(node_hits),
                               "extra_tokens": added["extra_tokens"]}
                stats[f"{label}_candidate_gain"] += bool(node_hits) and not prior
                stats[f"{label}_reader_gain"] += direct and not prior
                stats[f"{label}_prior_error_gain"] += direct and not prior and not row["correct"]
        print(domain, dict(stats), flush=True)
    write(args.output / "offline-audit.json", {"groups": groups, "details": details, "cases": len(rows),
                                               "api_calls": 0, "sealed_packets": sha(packet_file),
                                               "baseline": sha(baseline)})


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("policy", choices=ARMS)
    cli.add_argument("mode", choices=("prepare", "audit"))
    cli.add_argument("--assets", type=Path, required=True)
    cli.add_argument("--output", type=Path, required=True)
    cli.add_argument("--dataset-dir", type=Path, required=True)
    args = cli.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    rows, baseline = base(args.assets)
    if args.mode == "prepare":
        prepare(args, rows)
    else:
        sys.path.insert(0, str(args.assets / "groupmem-selection-fusion-20261208"))
        audit(args, rows, baseline)


if __name__ == "__main__":
    main()
