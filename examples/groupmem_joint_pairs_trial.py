"""Compare joint and pointwise scoring for the same two-source evidence bank."""

import argparse
from collections import Counter, defaultdict
from dataclasses import asdict
from decimal import Decimal
import fcntl
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from random import Random
import sys

from tokenizers import Tokenizer

from examples.groupmem import CORPORA
from examples.groupmem_claim_review import ReviewSources
from examples.groupmem_evidence_routes_trial import base, domain_config, read, sha, tokenizer, write
from examples.groupmem_joint_pairs import (
    ADJACENT_TIME, EXTRA_TOKENS, MAX_REFERENCE_MENTIONS, SourcePairs, pack, priority, rerank_text,
)
from examples.groupmem_source_spans import SourceSpan
from examples.groupmem_window_reader_trial import banks
from quotemem_team.store import digest


ARMS = ("independent", "joint", "ordinary")
TARGETS = {"multi_hop": 28, "knowledge_update": 12}
RUN_CAP = Decimal("9.00")
PROJECT_CAP = Decimal("750")
SEED = 12106339


def ranker(assets):
    registry = assets / "groupmem-deep-rerank-20261208/minilm-protocol.json"
    expected = read(registry)["engine"]
    local = assets / "groupmem-evidence-paths-20261205"
    files = {
        local / "offline.py": expected["wrapper_hash"],
        local / "model/model_qint8_arm64.onnx": expected["checkpoint_hash"],
        local / "model/tokenizer.json": expected["tokenizer_hash"],
    }
    if any(sha(path) != fingerprint for path, fingerprint in files.items()):
        raise ValueError("The local MiniLM checkpoint or loader changed")
    spec = spec_from_file_location("pair_ranker", local / "offline.py")
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.LocalRerank(local / "model", threads=6), {str(path): value for path, value in files.items()}


def prepare(args, baseline, measure):
    source = banks(args.assets)
    rerank, hashes = ranker(args.assets)
    write(args.output / "inputs.json", {"model_files": hashes, "dataset_commit": read(
        args.assets / "groupmem-minilm-full-20261210/full/protocol.json")["dataset_commit"],
        "max_reference_mentions": args.reference_max})
    manifest = {}
    for domain in sorted(CORPORA):
        path = args.output / f"{domain.lower()}-packets.json"
        if path.exists():
            manifest[path.name] = sha(path)
            continue
        archive, cases = domain_config(args.dataset_dir, domain)
        resolver = ReviewSources(archive)
        router = SourcePairs(archive, max_reference_mentions=args.reference_max)
        packets = {}
        for case in sorted(cases.keys() & source.keys()):
            row = baseline[case]
            if row["category"] not in TARGETS:
                continue
            question = cases[case].query.partition(": ")[2]
            prefix = row["evidence"]
            assert measure(prefix) == row["reader_tokens"]
            shown = {item["node"] for item in resolver.packets(prefix)} | set(row["opened"])
            bank, pairs = router.candidates(question, source[case], shown)
            excerpts = router.snippets(question, bank)
            flat, independent, joint = priority(question, bank, pairs, excerpts, rerank.score)
            packet = packets[case] = {"bank": list(bank), "candidate_pairs": [asdict(pair) for pair in pairs],
                                      "offsets": {node: [span.start, span.end] for node, span in excerpts.items()}}
            for arm, ranked in (("flat", ()), ("independent", independent), ("joint", joint)):
                result, accepted = pack(prefix, flat, ranked, archive, measure)
                assert result["context"][:len(prefix)] == prefix
                packet[arm] = {"selected": result["new_nodes"], "extra_tokens": result["extra_tokens"],
                               "pairs": [asdict(pair) for pair in accepted], "sha256": digest(result["context"])}
            if len(packets) % 20 == 0:
                print(f"{domain}: {len(packets)} prepared questions.", flush=True)
        write(path, packets)
        manifest[path.name] = sha(path)
        print(f"{domain}: sealed {len(packets)} questions.", flush=True)
    write(args.output / "manifest.json", manifest)


def read_packets(output):
    merged = {}
    for filename, fingerprint in read(output / "manifest.json").items():
        path = output / filename
        assert sha(path) == fingerprint
        rows = read(path)
        assert not merged.keys() & rows.keys()
        merged.update(rows)
    return merged


def evidence_for(archive, row, packet, count):
    context = row["evidence"]
    rendered = [archive.transcript.by_node[node].render() for node in packet["selected"]]
    evidence = [*context, *rendered]
    assert digest(evidence) == packet["sha256"]
    assert count(evidence) - count(context) == packet["extra_tokens"] <= EXTRA_TOKENS
    return {"context": evidence, "new_nodes": packet["selected"], "extra_tokens": packet["extra_tokens"]}


def offline(args, baseline, measure):
    from measure import contains, literal_evidence

    packets = read_packets(args.output)
    groups = defaultdict(Counter)
    max_references = read(args.output / "inputs.json").get("max_reference_mentions", 0)
    encoder = Tokenizer.from_file(str(args.assets / "groupmem-evidence-paths-20261205/model/tokenizer.json"))
    encoder.no_truncation()
    for domain in sorted(CORPORA):
        archive, cases = domain_config(args.dataset_dir, domain)
        router = SourcePairs(archive, max_reference_mentions=max_references)
        included = packets.keys() & cases.keys()
        tasks = {case: (domain, {"question": cases[case].query.partition(": ")[2], "answer": cases[case].answer})
                 for case in included}
        clues = literal_evidence(archive, included, tasks)
        for case in sorted(included):
            row, packet = baseline[case], packets[case]
            prior = contains(row["evidence"], clues[case])
            expected = set().union(*clues[case].values())
            candidate_pairs = {(pair["earlier"], pair["later"], pair["relation"]) for pair in packet["candidate_pairs"]}
            for pair in packet["candidate_pairs"]:
                one, two = (archive.transcript.by_node[pair[key]] for key in ("earlier", "later"))
                assert one.author != two.author and one.time <= two.time
                if pair["relation"] == "reply":
                    assert router.paths.parent[two.node] == one
                elif pair["relation"] == "shared_reference":
                    assert router.artifacts[one.node] & router.artifacts[two.node]
                else:
                    assert pair["relation"] == "nearby_complementary"
                    assert archive.membership[one.node] == archive.membership[two.node]
                    assert two.time - one.time <= ADJACENT_TIME
            for node, (left, right) in packet["offsets"].items():
                assert 0 <= left < right <= len(archive.transcript.by_node[node].text)
            shown = {node: rerank_text(SourceSpan(archive.transcript.by_node[node], *bounds))
                     for node, bounds in packet["offsets"].items()}
            question = tasks[case][1]["question"]
            joined = [(question, f"{shown[a]}\n{shown[b]}") for a, b, _ in candidate_pairs]
            clipped = sum(len(item.ids) > 184 for item in encoder.encode_batch(joined))
            for key in ("all", row["category"]):
                counts = groups[key]
                counts["n"] += 1
                counts["with_pairs"] += bool(candidate_pairs)
                counts["different_sets"] += set(packet["independent"]["selected"]) != set(packet["joint"]["selected"])
                counts["baseline_errors"] += not row["correct"]
                counts["pair_inputs"] += len(joined)
                counts["pair_inputs_over_model_limit"] += clipped
                counts["candidate_clues_in_prior_error"] += bool(expected & set(packet["bank"])) and not prior and not row["correct"]
            for arm in ("flat", "independent", "joint"):
                selected = packet[arm]
                assert len(selected["selected"]) == len(set(selected["selected"]))
                for pair in selected["pairs"]:
                    assert (pair["earlier"], pair["later"], pair["relation"]) in candidate_pairs
                    assert {pair["earlier"], pair["later"]} <= set(selected["selected"])
                result = evidence_for(archive, row, selected, measure)
                clue = contains(result["context"][len(row["evidence"]):], clues[case])
                for key in ("all", row["category"]):
                    groups[key][f"{arm}_clues_on_prior_errors"] += clue and not prior and not row["correct"]
                    groups[key][f"{arm}_selected_pairs"] += len(selected["pairs"])
        print(f"Audited {len(included)} {domain} source banks.", flush=True)
    write(args.output / "offline-audit.json", {"groups": groups, "api_calls": 0,
                                               "manifest_sha256": sha(args.output / "manifest.json")})


def live(args, baseline, measure):
    import paired as engine

    packets = read_packets(args.output)
    exclusions = [args.assets / name for name in (
        "groupmem-candidate-choice-20261206/fresh/frozen-cohort.json",
        "groupmem-joined-facets-20261207/protocol.json",
        "groupmem-joined-validation-20261207/protocol.json",
        "groupmem-depth-selection-20261210/roster.json",
        "groupmem-window-reader-20261210/roster.json",
    )]
    excluded = {case for path in exclusions for case in read(path)["cases"]}
    groups = defaultdict(list)
    for case in sorted(packets.keys() - excluded):
        packet = packets[case]
        if set(packet["joint"]["selected"]) != set(packet["independent"]["selected"]):
            groups[baseline[case]["category"]].append(case)
    rng = Random(SEED)
    sample = [case for kind, n in TARGETS.items() for case in rng.sample(groups[kind], min(n, len(groups[kind])))]
    rng.shuffle(sample)
    assert sample and len(sample) == len(set(sample))
    chosen = set(sample)
    tasks, evidence = {}, {}
    for domain in CORPORA:
        archive, cases = domain_config(args.dataset_dir, domain)
        for case in chosen & cases.keys():
            item, row = cases[case], baseline[case]
            tasks[case] = {"question": item.query.partition(": ")[2], "asking_user_id": item.asker,
                           "answer": item.answer}
            frame = packets[case]
            evidence[case] = {arm: evidence_for(archive, row, frame[arm], measure) for arm in ARMS[:2]}
            evidence[case]["ordinary"] = {"context": row["evidence"], "new_nodes": [], "extra_tokens": 0}
    assert tasks.keys() == evidence.keys() == chosen
    engine.OUT, engine.ARM, engine.TOTAL, engine.CAP = args.output / "paired", ARMS, PROJECT_CAP, RUN_CAP
    engine.OUT.mkdir(exist_ok=True)
    ledger = args.assets / "groupmem-window-reader-20261210/paired/audit.json"
    prior = Decimal(read(ledger)["cumulative_upper_cny"])
    assert prior + RUN_CAP <= PROJECT_CAP
    provider = engine.load("joint_source_provider", args.assets / "groupmem-v4-flash-0731-20261203/run.py")
    provider.CAP, provider.peak = int(RUN_CAP * engine.UNITS), lambda now: True
    grader = engine.load("joint_source_grader", args.assets / "groupmem-update-trails-20261204/paid.py")
    prompts, parser = grader.prompts_and_parser()
    hasher = engine.load("joint_source_hash", args.assets / "groupmem-preview-full-812b83c-20261205/run.py")
    source = read(args.assets / "groupmem-minilm-full-20261210/full/protocol.json")
    assert provider.MODEL == source["model"] and hasher.digest(prompts) == source["prompts_sha256"]
    protocol = {"cases": sample, "arms": ARMS, "seed": SEED, "model": provider.MODEL, "prior_cny": str(prior),
                "cap_cny": str(RUN_CAP), "project_cap_cny": str(PROJECT_CAP), "ledger_sha256": sha(ledger),
                "source_sha256": sha(args.output / "manifest.json"), "prompts_sha256": source["prompts_sha256"],
                "exclusions": {str(path.relative_to(args.assets)): sha(path) for path in exclusions},
                "evidence_sha256": digest(evidence), "sampling": "random by question type among changed source sets"}
    write(engine.OUT / "protocol.json", protocol)
    frame = provider, prompts, parser, tasks, baseline, evidence, protocol
    print(f"Sealed {len(sample)} paired cases.", flush=True)
    if args.mode == "live" and not engine.live(frame, args.key_file, 8, len(sample)):
        engine.audit(frame)
        return 2
    if not engine.audit(frame):
        return 1
    audit = read(engine.OUT / "audit.json")
    assert audit["response_replay"] == audit["saved_receipts"]
    from measure import pair_metrics

    comparisons = defaultdict(list)
    for row in engine.load_stream(engine.OUT / "pairs.jsonl"):
        flags = row["arms"]["ordinary"]["correct"], row["arms"]["joint"]["correct"]
        comparisons["all"].append(flags)
        comparisons[row["category"]].append(flags)
    write(args.output / "joint-vs-ordinary.json", {group: pair_metrics(flags)
                                                   for group, flags in comparisons.items()})
    return 0


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("mode", choices=("prepare", "offline", "live", "audit"))
    cli.add_argument("--assets", type=Path, required=True)
    cli.add_argument("--dataset-dir", type=Path, required=True)
    cli.add_argument("--output", type=Path, required=True)
    cli.add_argument("--key-file", type=Path)
    cli.add_argument("--reference-max", type=int, default=MAX_REFERENCE_MENTIONS,
                     help="Maximum archive-wide mentions for a shared reference edge, or zero for unbounded")
    args = cli.parse_args()
    if args.reference_max < 0:
        cli.error("--reference-max must be nonnegative")
    if args.mode == "live" and args.key_file is None:
        cli.error("live mode requires --key-file")
    args.output.mkdir(parents=True, exist_ok=True)
    for helper in ("groupmem-selection-fusion-20261208", "groupmem-scoped-followup-20261208"):
        sys.path.insert(0, str(args.assets.resolve() / helper))
    baseline, _ = base(args.assets)
    measure = tokenizer(args.assets)
    with (args.output / ".lock").open("a") as guard:
        fcntl.flock(guard, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if args.mode == "prepare":
            prepare(args, baseline, measure)
        elif args.mode == "offline":
            offline(args, baseline, measure)
        else:
            return live(args, baseline, measure)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
