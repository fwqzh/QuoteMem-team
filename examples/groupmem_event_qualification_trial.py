"""Replay bounded event qualification on previously sealed archive rankings."""

import argparse
from collections import Counter
import json
from pathlib import Path
import sys

from examples.groupmem import CORPORA
from examples.groupmem_bge_segments import READ_TOKENS, reader_packet, render_selection
from examples.groupmem_claim_review import ReviewSources
from examples.groupmem_event_qualification import EventQualification, LinkedEventQualification
from examples.groupmem_evidence_routes_trial import base, domain_config, read, sha, write
from examples.groupmem_reader_coverage_trial import fast_tokenizer
from examples.groupmem_subject_links_trial import DEPTH


ARMS = ("event_keys", "bound_event", "missing_event", "linked_event")
INDEX = "groupmem-event-index-20261210"


def prepare(args, rows, baseline, index_audit):
    root = args.assets / INDEX
    measure = fast_tokenizer(args.assets)
    output = {}
    for domain in CORPORA:
        archive, questions = domain_config(args.dataset_dir, domain)
        source = root / domain.lower() / "rankings.json"
        proof = index_audit["manifests"][domain]
        assert proof["baseline"] == sha(baseline) and proof["rankings"] == sha(source)
        ranked = read(source)
        resolver = ReviewSources(archive)
        qualification = EventQualification(archive)
        linked = LinkedEventQualification(archive)
        for key, question in questions.items():
            prefix = rows[key]["evidence"]
            visible = resolver.packets(prefix)
            event = ranked[key]["event_keys"]
            bank = event["ranked"][:DEPTH]
            assert not set(bank) & ({item["node"] for item in visible} | set(rows[key]["opened"]))
            text = question.query.partition(": ")[2]
            banks, score = qualification.rank(text, visible, bank)
            banks["linked_event"] = [node for node in linked.rank(text, visible, bank)
                                     if node not in rows[key]["opened"]]
            frame = output[key] = {"baseline_strength": score}
            frame["event_keys"] = {"selected": event["packed"], "tokens": event["extra"]}
            for arm, nominees in banks.items():
                context, selected, extra = reader_packet(prefix, nominees, archive, measure)
                assert context[:len(prefix)] == prefix and extra <= READ_TOKENS
                frame[arm] = {"selected": selected, "tokens": extra}
        print(domain, len(questions), "qualified", flush=True)
    assert rows.keys() == output.keys()
    destination = args.output / "packets.json"
    write(destination, output)
    write(args.output / "seal.json", {"packets": sha(destination), "baseline": sha(baseline),
                                     "event_audit": sha(root / "offline-audit.json")})


def audit(args, rows, baseline, index_audit):
    from measure import contains, literal_evidence

    seal = read(args.output / "seal.json")
    path = args.output / "packets.json"
    root = args.assets / INDEX
    assert seal == {"packets": sha(path), "baseline": sha(baseline), "event_audit": sha(root / "offline-audit.json")}
    packets = read(path)
    assert packets.keys() == rows.keys()
    previous = root / "paired/pairs.jsonl"
    previous_audit = read(root / "paired/audit.json")
    assert sha(previous) == previous_audit["sha256"][previous.name]
    live = {item["case"]: item["arms"] for item in map(json.loads, previous.read_text().splitlines())}
    groups, details = {}, {}
    for domain in CORPORA:
        archive, questions = domain_config(args.dataset_dir, domain)
        tasks = {key: (domain, {"answer": case.answer, "question": case.query.partition(": ")[2]})
                 for key, case in questions.items()}
        references = literal_evidence(archive, questions, tasks)
        for key in questions:
            original = index_audit["cases"][key]
            cohorts = ["all", rows[key]["category"], *original["groups"][2:]]
            old = live.get(key)
            if old:
                cohorts.append("paired_sample")
                if old["ordinary"]["correct"] and not old["event_keys"]["correct"]:
                    cohorts.append("regressed_vs_ordinary")
                if old["dense"]["correct"] and not old["event_keys"]["correct"]:
                    cohorts.append("regressed_vs_dense")
            buckets = [groups.setdefault(group, Counter()) for group in dict.fromkeys(cohorts)]
            for bucket in buckets:
                bucket["total"] += 1
            row = packets[key]
            paths = references[key]
            seen = contains(rows[key]["evidence"], paths)
            detail = details[key] = {"groups": cohorts}
            for arm in ARMS:
                selected = [item["node"] for item in row[arm]["selected"]]
                assert all(item["range"] is None for item in row[arm]["selected"])
                passages = [render_selection(archive, node)[1] for node in selected]
                hit = not seen and contains(passages, paths)
                reused = "ordinary" if not selected else ("event_keys" if row[arm] == row["event_keys"] else "")
                detail[arm] = {"hit": hit, "reuse": reused, "nodes": selected}
                for bucket in buckets:
                    bucket[f"{arm}_triggered"] += bool(selected)
                    bucket[f"{arm}_phrase"] += hit
                    bucket[f"{arm}_tokens"] += row[arm]["tokens"]
                    if old:
                        bucket[f"{arm}_known"] += bool(reused)
                        bucket[f"{arm}_known_correct"] += bool(reused and old[reused]["correct"])
            assert detail["event_keys"]["hit"] == original["new"]["event_keys"]
        print(domain, len(questions), "audited", flush=True)
    write(args.output / "offline-audit.json", {"groups": groups, "cases": details, "inputs": seal, "api_calls": 0})


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("mode", choices=("prepare", "audit"))
    for name in ("assets", "dataset-dir", "output"):
        cli.add_argument(f"--{name}", type=Path, required=True)
    args = cli.parse_args()
    args.output.mkdir(exist_ok=True, parents=True)
    rows, baseline = base(args.assets)
    index_audit = read(args.assets / INDEX / "offline-audit.json")
    if args.mode == "prepare":
        prepare(args, rows, baseline, index_audit)
    else:
        sys.path.insert(0, str(args.assets / "groupmem-selection-fusion-20261208"))
        audit(args, rows, baseline, index_audit)


if __name__ == "__main__":
    main()
