"""Evaluate question-shaped search keys on frozen banks of original messages."""

import argparse
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import closing
from decimal import Decimal
import fcntl
from itertools import zip_longest
import json
from pathlib import Path
from random import Random
import re
import sys

import httpx
import numpy as np

from examples.groupmem_source_keys import SYSTEM, parse, prompt
from examples.groupmem_topic_time_trial import read, unique
from quotemem_team.store import digest


CAP = Decimal("11")
TOTAL = Decimal("600")
COHORT_SEED = 121210
BATCH = 24
DEPTHS = (10, 26, 36)


def prepare(assets, output):
    from compare import CORPORA, EpisodeIndex, FRESH, REVISION, load_stream, sha, tasks_for, verified
    from paired import UNITS, freeze, load

    topic = assets / "groupmem-topic-time-20261210"
    old = read(topic / "audit.json")
    probe = read(topic / "depth-audit.json")
    assert sha(topic / "protocol.json") == old["protocol_sha256"]
    ledger = assets / "groupmem-source-claims-20261210/audit.json"
    before = Decimal(read(ledger)["cumulative_upper_cny"])
    assert before + CAP <= TOTAL
    diagnostic = set(probe["results"])
    assert len(diagnostic) == probe["n"] == 68
    prior = {row["case"]: row for row in load_stream(FRESH / "pairs.jsonl")}
    groups = defaultdict(list)
    for case in sorted(set(read(topic / "protocol.json")["cases"]) - diagnostic):
        groups[prior[case]["category"]].append(case)
    rng = Random(COHORT_SEED)
    controls = {case for _, group in sorted(groups.items()) for case in rng.sample(group, 6)}
    assert len(controls) == 36 and not controls & diagnostic
    batches, data, file_hashes = {}, {}, {}
    for domain, (source_hash, _) in sorted(CORPORA.items()):
        questions = tasks_for(domain)
        group = sorted((diagnostic | controls) & questions.keys())
        r1, r2 = (topic / f"{domain.lower()}{suffix}-ranks.json" for suffix in ("", "-depth"))
        assert sha(r1) == old["ranking_hashes"][domain.lower()]
        file_hashes.update({str(path): sha(path) for path in (r1, r2)})
        shallow, deep = read(r1), read(r2)
        banks = {}
        for case in group:
            baseline = shallow[case]["opened"]["ranks"]["topic"]
            if case in diagnostic:
                assert deep[case]["plain"][:36] == baseline
                banks[case] = deep[case]["plain"][:100]
            else:
                banks[case] = baseline
        archive_path = Path("groupmem-source/data/final") / domain / f"synthetic_domain_channels_rolevariants_{domain}.json"
        archive = EpisodeIndex(json.loads(verified(archive_path, source_hash)), declared=True)
        originals = archive.transcript.by_node
        indexed = set().union(*map(set, banks.values()))
        assert indexed <= originals.keys()
        ordered = sorted(indexed, key=lambda node: (originals[node].channel, originals[node].time, node))
        for start in range(0, len(ordered), BATCH):
            name = f"{domain}/{start // BATCH:04d}"
            batches[name] = tuple(originals[node] for node in ordered[start:start + BATCH])
        data[domain] = (archive, questions, banks)
    provider_file = assets / "groupmem-v4-flash-0731-20261203/run.py"
    provider = load("source_keys_provider", provider_file)
    assert provider.MODEL == "deepseek-v4-flash-0731"
    provider.CAP = int(CAP * UNITS)
    provider.peak = lambda now: True
    protocol = {
        "model": provider.MODEL, "dataset": REVISION, "cap_cny": str(CAP), "prior_cny": str(before),
        "project_cap_cny": str(TOTAL), "batch_size": BATCH, "prompt_sha256": digest(SYSTEM),
        "information_for_indexing": "original bodies, channels, and authors, with no benchmark question fields",
        "bank_selection": "fixed dense source pools generated before indexing from query and original sources",
        "diagnostic_cases": sorted(diagnostic), "non_diagnostic_cases": sorted(controls), "cutoffs": list(DEPTHS),
        "primary": "at 36, original dense interleaved with source-generated keys vs the same raw bank's dense order",
        "gate": "at least five additional earlier misses with a new clue, net of losses",
        "hashes": {**file_hashes, **{str(path): sha(path) for path in (
            Path(__file__), Path("examples/groupmem_source_keys.py"), provider_file, ledger, topic / "depth-audit.json",
        )}},
        "batches": {name: digest(prompt(contents)) for name, contents in batches.items()},
    }
    freeze(output / "protocol.json", protocol)
    print(f"Verified {sum(map(len, batches.values()))} originals in {len(batches)} source-only requests.", flush=True)
    return provider, batches, data, protocol


def record(name, messages, response, finish):
    keys = parse(response, messages)
    if keys is None or finish == "length":
        return None
    return {
        "batch": name, "finish": finish, "response": response,
        "keys": [{"node": entry.span.message.node, "start": entry.span.start, "end": entry.span.end, "key": entry.key}
                 for entry in keys],
    }


def generate(output, provider, batches, keyfile, workers):
    from compare import load_stream

    path = output / "responses.jsonl"
    saved = load_stream(path) if path.exists() else []
    done = {item["batch"] for item in saved}
    assert len(saved) == len(done) and done <= batches.keys()
    key = re.search(r"\bsk-[A-Za-z0-9_.-]{12,}", keyfile.read_text())
    if key is None:
        raise ValueError("Benchmark credential file has no usable key")
    meter = provider.Meter(output / "cost.jsonl")
    with (closing(meter.ledger),
          httpx.Client(headers={"Authorization": "Bearer " + key.group()},
                       timeout=httpx.Timeout(100, connect=12), follow_redirects=False,
                       limits=httpx.Limits(max_connections=workers, max_keepalive_connections=workers)) as client,
          path.open("a") as output_rows, (output / "errors.jsonl").open("a") as errors):
        engine = provider.Evaluator(client, meter, {}, {})

        def request(name, messages):
            source = prompt(messages)
            for stage, limit in (("source_keys", 3700), ("source_keys_retry", 5600)):
                response, finish = engine.call(name, stage, SYSTEM, source, thinking=False, limit=limit)
                result = record(name, messages, response, finish)
                if result is not None:
                    return result
            raise ValueError("Incomplete source-key response")

        with ThreadPoolExecutor(max_workers=workers) as pool:
            pending = {pool.submit(request, name, messages): name for name, messages in batches.items() if name not in done}
            for future in as_completed(pending):
                name = pending[future]
                try:
                    row = future.result()
                except (ValueError, httpx.TransportError, provider.APIError, provider.BudgetStop) as error:
                    reason = str(error) if isinstance(error, (provider.APIError, provider.BudgetStop)) else type(error).__name__
                    provider.write_row(errors, {"batch": name, "error": reason})
                    continue
                provider.write_row(output_rows, row)
                done.add(name)
                if len(done) % 24 == 0 or len(done) == len(batches):
                    print(f"Generated {len(done)}/{len(batches)} batches, upper CNY {meter.spent / 2_000_000:.4f}.",
                          flush=True)
    return done == batches.keys()


def measure(assets, output, provider, batches, domains, protocol):
    from compare import literal_evidence, load_stream, pair_metrics, sha, write
    from paired import UNITS, freeze, load

    seen = set()
    keys_by_domain = defaultdict(dict)
    for row in load_stream(output / "responses.jsonl"):
        name = row["batch"]
        assert name not in seen and record(name, batches[name], row["response"], row["finish"]) == row
        assert digest(prompt(batches[name])) == protocol["batches"][name]
        seen.add(name)
        indexed = keys_by_domain[name.split("/")[0]]
        for item in row["keys"]:
            assert item["node"] not in indexed
            indexed[item["node"]] = item["key"]
    assert seen == batches.keys()
    model = assets / "groupmem-source-spans-20261205"
    manifest = read(model / "encode-protocol.json")
    for name, field in (("model_quantized.onnx", "model_hash"), ("tokenizer.json", "tokenizer_hash")):
        assert sha(model / "model" / name) == manifest[field]
    bge = load("source_keys_bge", model / "encode.py")
    encoder = bge.Embedder(model / "model", 6)
    frozen = {}
    for name, (archive, tasks, banks) in domains.items():
        cases = sorted(banks)
        indexed = keys_by_domain[name]
        nodes = sorted(indexed)
        if not nodes:
            raise ValueError(f"The {name} archive produced no validated search keys")
        vectors = encoder.encode([bge.QUERY_PREFIX + indexed[node] for node in nodes])
        offsets = {node: index for index, node in enumerate(nodes)}
        requests = encoder.encode([bge.QUERY_PREFIX + tasks[case][1]["question"] for case in cases])
        conditions = {}
        for case, scores in zip(cases, requests @ vectors.T, strict=True):
            bank = banks[case]
            matching = sorted((node for node in bank if node in offsets),
                              key=lambda node: (-float(scores[offsets[node]]), node))
            mixed = [node for pair in zip_longest(bank, matching) for node in pair]
            conditions[case] = {"dense": bank[:36], "key": unique(matching, bank, count=36),
                                "mixed": unique(mixed, count=36)}
            assert all(len(lane) == len(set(lane)) == 36 and set(lane) <= set(bank) for lane in conditions[case].values())
        freeze(output / f"{name.lower()}-ranking.json", conditions)
        frozen[name] = conditions
    groups = defaultdict(list)
    for name, (archive, tasks, banks) in domains.items():
        evidence = literal_evidence(archive, banks, tasks)
        for case, refs in evidence.items():
            ids = set().union(*refs.values())
            if not ids:
                continue
            arm = "diagnostic" if case in protocol["diagnostic_cases"] else "control"
            for depth in DEPTHS:
                result = {mode: bool(ids.intersection(lane[:depth])) for mode, lane in frozen[name][case].items()}
                for group in (arm, arm + "_" + tasks[case][1]["id"].rsplit("_", 1)[0]):
                    groups[group, depth].append(result)
    stats = {f"{group}@{depth}": {
        "n": len(rows), **{mode: sum(row[mode] for row in rows) for mode in rows[0]},
        "mixed_vs_dense": pair_metrics([(row["dense"], row["mixed"]) for row in rows]),
    } for (group, depth), rows in groups.items()}
    assert stats["diagnostic@36"]["n"] == 68 and stats["diagnostic@36"]["dense"] == 10
    costs = load_stream(output / "cost.jsonl")
    booked = {row["request"]: row["reserve"] for row in costs if row["event"] == "reserve"}
    settled = {row["request"]: row["cost_half_micro_cny"] for row in costs if row["event"] == "settle"}
    assert booked.keys() == settled.keys() and len(costs) == 2 * len(booked)
    assert all(0 <= cost <= booked[key] for key, cost in settled.items())
    spent = Decimal(sum(settled.values())) / UNITS
    cumulative = Decimal(protocol["prior_cny"]) + spent
    assert spent <= CAP and cumulative <= TOTAL
    report = {
        "originals": sum(map(len, batches.values())), "batches": len(seen),
        "keys": sum(map(len, keys_by_domain.values())), "groups": stats,
        "requests": len(settled), "run_upper_cny": str(spent), "cumulative_upper_cny": str(cumulative),
        "remaining_cny": str(TOTAL - cumulative),
        "hashes": {name: sha(output / name) for name in ("protocol.json", "cost.jsonl", "responses.jsonl")},
    }
    write(output / "audit.json", report)
    print(json.dumps({key: report[key] for key in ("originals", "keys", "run_upper_cny", "remaining_cny")}), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--assets", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--key-file", type=Path)
    parser.add_argument("--workers", type=int, default=14, choices=range(1, 25))
    parser.add_argument("--audit", action="store_true")
    args = parser.parse_args()
    assets, output = args.assets.resolve(), args.output.resolve()
    sys.path.insert(0, str(assets / "groupmem-scoped-followup-20261208"))
    output.mkdir(parents=True, exist_ok=True)
    with (output / ".lock").open("a") as guard:
        fcntl.flock(guard, fcntl.LOCK_EX | fcntl.LOCK_NB)
        provider, batches, domains, protocol = prepare(assets, output)
        if args.key_file and not generate(output, provider, batches, args.key_file, args.workers):
            return 2
        if args.key_file or args.audit:
            measure(assets, output, provider, batches, domains, protocol)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
