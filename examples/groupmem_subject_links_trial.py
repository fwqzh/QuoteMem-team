"""Compare subject-linked archive retrieval to matched controls without API calls."""

import argparse
from collections import Counter
from itertools import zip_longest
from pathlib import Path
import sys

from examples.groupmem import CORPORA
from examples.groupmem_bge_segments import reader_packet, READ_TOKENS, render_selection
from examples.groupmem_claim_review import ReviewSources
from examples.groupmem_evidence_routes_trial import base, domain_config, read, sha, write
from examples.groupmem_reader_coverage_trial import fast_tokenizer
from examples.groupmem_subject_links import ARMS, SubjectLinks


DEPTH = 26
CUTS = (10, DEPTH, 100)
TRIAL_ARMS = (*ARMS, "dense", "dense_phrases")


def dense_bank(assets, domain):
    directory = assets / "groupmem-bge-segments-20261210" / domain.lower()
    path = directory / "ranks.json"
    checksum = sha(path)
    if checksum != read(directory / "ranks-audit.json")["ranks_sha256"]:
        raise ValueError("The dense comparison rankings failed their checksum")
    return read(path), checksum


def prepare(args, rows, baseline):
    measure = fast_tokenizer(args.assets)
    ranked, dense_inputs = {}, {}
    for domain in CORPORA:
        archive, cases = domain_config(args.dataset_dir, domain)
        dense, dense_inputs[domain] = dense_bank(args.assets, domain)
        resolver = ReviewSources(archive)
        router = SubjectLinks(archive)
        for key, case in cases.items():
            row = rows[key]
            prefix = row["evidence"]
            assert measure(prefix) == row["reader_tokens"]
            packets = resolver.packets(prefix)
            visible = {packet["node"] for packet in packets} | set(row["opened"])
            banks, anchors = router.rank(case.query.partition(": ")[2], packets, visible)
            banks["dense"] = [node for node in dense[key]["complete"] if node not in visible][:100]
            banks["dense_phrases"] = list(dict.fromkeys(
                node for pair in zip_longest(banks["dense"], banks["phrases"])
                for node in pair if node is not None
            ))[:100]
            frame = ranked[key] = {"anchors": anchors}
            for arm, bank in banks.items():
                assert len(bank) == len(set(bank)) and not visible.intersection(bank)
                context, selected, extra = reader_packet(prefix, bank[:DEPTH], archive, measure)
                assert context[:len(prefix)] == prefix and extra <= READ_TOKENS
                frame[arm] = {"ranked": bank, "packed": [item["node"] for item in selected],
                              "extra_tokens": extra}
        print(domain, len(cases), "sealed", flush=True)
    assert ranked.keys() == rows.keys()
    path = args.output / "rankings.json"
    write(path, ranked)
    write(args.output / "prepare.json", {"baseline": sha(baseline), "rankings": sha(path),
                                         "dense_inputs": dense_inputs, "reader_depth": DEPTH})


def apply_audit(args, rows, baseline):
    from measure import contains, literal_evidence

    path = args.output / "rankings.json"
    proof = read(args.output / "prepare.json")
    assert proof["rankings"] == sha(path) and proof["baseline"] == sha(baseline)
    ranked = read(path)
    assert ranked.keys() == rows.keys()
    rescue = read(args.assets / "groupmem-missing-update-probe-20261210/rescue-source-audit.json")
    assert rescue["baseline_sha256"] == sha(baseline)
    rescued = {item["case"]: set(item["appended"])
               for group in rescue["cases"].values() for item in group}
    groups, details = {}, {}
    for domain in CORPORA:
        archive, cases = domain_config(args.dataset_dir, domain)
        router = SubjectLinks(archive)
        messages = archive.transcript.by_node
        tasks = {key: (domain, {"answer": case.answer, "question": case.query.partition(": ")[2]})
                 for key, case in cases.items()}
        references = literal_evidence(archive, tasks, tasks)
        for key in cases:
            row, frame, paths = rows[key], ranked[key], references[key]
            cohorts = ["all", row["category"]]
            visible = contains(row["evidence"], paths)
            if paths and not visible:
                cohorts.append("searchable_phrase_missing")
                if not row["correct"]:
                    cohorts.append("prior_miss_with_missing_phrase")
                    if row["category"] == "knowledge_update":
                        cohorts.append("update_miss_with_missing_phrase")
            diagnostic = rescued.get(key, set())
            if diagnostic:
                cohorts.append("diagnostic_rescues")
            stats = [groups.setdefault(group, Counter()) for group in cohorts]
            for group in stats:
                group.update(total=1, has_anchor=bool(frame["anchors"]))
            matched = set().union(*paths.values())
            reachable = {router.membership[node] for node in frame["anchors"]}
            compatible = {node for node in matched | diagnostic if router.membership[node] in reachable}
            forward = {node for node in compatible if any(
                router.membership[anchor] == router.membership[node] and messages[anchor].time < messages[node].time
                for anchor in frame["anchors"]
            )}
            info = details[key] = {"cohorts": cohorts}
            for group in stats:
                group["reference_in_anchored_scope"] += not visible and bool(matched & compatible)
                group["forward_reference_in_anchored_scope"] += not visible and bool(matched & forward)
                group["diagnostic_in_anchored_scope"] += bool(diagnostic & compatible)
                group["forward_diagnostic_in_anchored_scope"] += bool(diagnostic & forward)
            for arm in TRIAL_ARMS:
                bank = frame[arm]
                packed = [render_selection(archive, node)[0] for node in bank["packed"]]
                hit = not visible and contains(packed, paths)
                info[arm] = {"exposed_new_phrase": hit,
                             "ranked_reference_sources": sorted(matched.intersection(bank["ranked"])),
                             "packed_diagnostic_sources": sorted(diagnostic.intersection(bank["packed"]))}
                for group in stats:
                    group[f"{arm}_added_sources"] += len(bank["packed"])
                    group[f"{arm}_added_tokens"] += bank["extra_tokens"]
                    group[f"{arm}_new_phrase"] += hit
                    group[f"{arm}_diagnostic_source_packed"] += bool(info[arm]["packed_diagnostic_sources"])
                    for cut in CUTS:
                        bank_cut = bank["ranked"][:cut]
                        group[f"{arm}_reference_top{cut}"] += not visible and bool(matched.intersection(bank_cut))
                        if diagnostic:
                            group[f"{arm}_diagnostic_top{cut}"] += bool(diagnostic.intersection(bank_cut))
            dense_hit = info["dense"]["exposed_new_phrase"]
            for arm in (*ARMS, "dense_phrases"):
                hit = info[arm]["exposed_new_phrase"]
                for group in stats:
                    group[f"{arm}_only_vs_dense"] += hit and not dense_hit
                    group[f"dense_only_vs_{arm}"] += dense_hit and not hit
        print(domain, len(cases), "audited", flush=True)
    write(args.output / "offline-audit.json", {"groups": groups, "details": details,
                                               "api_calls": 0, "inputs": proof})


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("mode", choices=("prepare", "audit"))
    cli.add_argument("--assets", type=Path, required=True)
    cli.add_argument("--output", type=Path, required=True)
    cli.add_argument("--dataset-dir", type=Path, required=True)
    args = cli.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    rows, baseline = base(args.assets)
    if args.mode == "prepare":
        prepare(args, rows, baseline)
    else:
        sys.path.insert(0, str(args.assets / "groupmem-selection-fusion-20261208"))
        apply_audit(args, rows, baseline)


if __name__ == "__main__":
    main()
