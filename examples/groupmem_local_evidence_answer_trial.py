"""Test original-message retrieval by local highlighting on new paired questions."""

import argparse
from collections import defaultdict
from decimal import Decimal
import fcntl
from itertools import zip_longest
import json
from pathlib import Path
from random import Random
import sys

from examples.groupmem_claim_review import ReviewSources
from examples.groupmem_local_evidence import LocalHighlight
from examples.groupmem_local_evidence_trial import CHECKPOINTS, score_mode
from examples.groupmem_topic_time import TopicTime
from examples.groupmem_topic_time_trial import best_sources, read, unique
from quotemem_team.store import digest


CAP = Decimal("7.5")
TOTAL = Decimal("600")
SEED = 101236783
EXTRA_TOKENS = 1600
SAMPLE = {"knowledge_update": 12, "multi_hop": 12, "abstention": 8, "term_ambiguity": 6,
          "temporal": 5, "user_implicit": 5}
ARMS = ("minilm", "highlighter", "frozen_reader")


def extend(prefix, candidates, archive, measure):
    """Append whole originals while preserving the ordinary evidence completely."""
    before = measure(prefix)
    passages, added = list(prefix), []
    for node in candidates:
        if len(added) == 10:
            break
        message = archive.transcript.by_node[node]
        rendered = message.render()
        phase = archive.episodes[archive.membership[node]].phase
        if phase:
            rendered += f"\nConversation phase: {phase}"
        if measure([*passages, rendered]) <= before + EXTRA_TOKENS:
            passages.append(rendered)
            added.append(node)
    return {"context": passages, "new_nodes": added, "extra_tokens": measure(passages) - before}


def prepare(assets, output, base):
    from compare import CORPORA, EpisodeIndex, FRESH, RESERVE, REVISION, sha, tasks_for, verified
    from compare_dense import MODEL, SPANS, matrices
    from paired import freeze, load

    import numpy as np

    result = assets / "groupmem-local-evidence-20261210/verbatim-results/audit.json"
    gain = read(result)["mixed_vs_minilm"]
    assert gain["new"] - gain["lost"] >= 5
    index = assets / "groupmem-topic-time-20261210"
    original_roster = read(index / "protocol.json")["cases"]
    exclusions = (
        RESERVE, index / "depth-protocol.json",
        assets / "groupmem-verify-candidates-20261210/protocol.json",
        assets / "groupmem-source-claims-20261210/protocol.json",
    )
    excluded = {case for path in exclusions for case in read(path)["cases"]}
    by_kind = defaultdict(list)
    for case in sorted(set(original_roster) - excluded):
        by_kind[base[case]["category"]].append(case)
    rand = Random(SEED)
    roster = [case for kind, size in sorted(SAMPLE.items()) for case in rand.sample(by_kind[kind], size)]
    rand.shuffle(roster)
    assert len(set(roster)) == sum(SAMPLE.values())
    model_path = result.parent.parent / "verbatim"
    assert sha(model_path / "model.safetensors") == CHECKPOINTS["verbatim"][3]
    highlighter = LocalHighlight(model_path)
    original = assets / "groupmem-evidence-paths-20261205"
    path = original / "model"
    minilm_protocol = assets / "groupmem-deep-rerank-20261208/minilm-protocol.json"
    minilm = read(minilm_protocol)["engine"]
    assert sha(path / "model_qint8_arm64.onnx") == minilm["checkpoint_hash"]
    assert sha(path / "tokenizer.json") == minilm["tokenizer_hash"]
    assert sha(original / "offline.py") == minilm["wrapper_hash"]
    reranker = load("local_evidence_minilm", original / "offline.py").LocalRerank(path, threads=4)
    embed = load("local_evidence_bge", SPANS / "encode.py")
    embedder = embed.Embedder(MODEL, 6)
    helper = load("local_evidence_count", assets / "groupmem-conversation-windows-20261205/prepare.py")
    measure = helper.counter(FRESH / "tokenizer.zip")
    count = lambda passages: count_passages(measure, passages)
    freeze(output / "protocol.json", {
        "model": "deepseek-v4-flash-0731", "dataset": REVISION, "cases": roster,
        "seed": SEED, "sample": SAMPLE, "caps": {"extra_tokens": EXTRA_TOKENS, "cny": str(CAP)},
        "arms": list(ARMS), "sealed": "same full baseline, same dense bank, different original-message ranking",
        "gate": "five net gains over MiniLM without a net loss on abstention",
        "hashes": {str(file): sha(file) for file in (Path(__file__), result, minilm_protocol, FRESH / "pairs.jsonl",
                    Path("examples/groupmem_local_evidence.py"), Path("examples/groupmem_local_evidence_trial.py"),
                    FRESH / "tokenizer.zip", *exclusions)},
    })
    for domain, (source_hash, _) in sorted(CORPORA.items()):
        questions = tasks_for(domain)
        choices = sorted(set(roster) & questions.keys())
        raw = Path("groupmem-source/data/final") / domain / f"synthetic_domain_channels_rolevariants_{domain}.json"
        archive = EpisodeIndex(json.loads(verified(raw, source_hash)), declared=True)
        route = TopicTime(archive)
        resolver = ReviewSources(archive)
        nodes = sorted(archive.transcript.by_node)
        positions = {node: index for index, node in enumerate(nodes)}
        (documents, _), _ = matrices(domain, archive.transcript)
        all_cases = sorted(set(original_roster) & questions.keys())
        queries = embedder.encode([embed.QUERY_PREFIX + questions[case][1]["question"] for case in all_cases])
        scores = {case: values for case, values in zip(all_cases, queries @ documents.T, strict=True) if case in choices}
        packets = {}
        for case in choices:
            question = questions[case][1]["question"]
            prefix = base[case]["evidence"]
            opened = base[case]["opened"]
            assert count(prefix) == base[case]["reader_tokens"]
            seen = {source["node"] for source in resolver.packets(prefix)} | set(opened)
            _, pool, _ = route.pools(route.anchors(question, opened=opened), exclude=seen)
            raw_ids = best_sources(pool, positions, scores[case], 100)
            nearest = [nodes[i] for i in np.argsort(-scores[case], kind="stable") if nodes[i] not in seen][:100]
            bank = unique(raw_ids, nearest, count=100)
            assert len(bank) == len(set(bank)) == 100 and not (set(bank) & seen)
            messages = [archive.transcript.by_node[node] for node in bank]
            hi_scores, _ = score_mode(highlighter, "verbatim", question, messages)
            mini_scores = reranker.score(question, [m.render() for m in messages])
            ranked = {}
            for arm, values in (("minilm", mini_scores), ("highlighter", hi_scores)):
                reordered = [node for _, node in sorted(zip(values, bank, strict=True), key=lambda item: -item[0])]
                mixed = unique([node for pair in zip_longest(bank, reordered) for node in pair], count=36)
                ranked[arm] = extend(prefix, mixed, archive, count)
            ranked["frozen_reader"] = {"context": prefix, "new_nodes": [], "extra_tokens": 0}
            packets[case] = ranked
        freeze(output / f"{domain.lower()}-packets.json", packets)
        print(f"Sealed {len(packets)} {domain} paired reader contexts.", flush=True)
    freeze(output / "packets-manifest.json", {
        name: sha(output / f"{name}-packets.json") for name in map(str.lower, CORPORA)
    })


def count_passages(counter, passages):
    return counter("\n\n".join(f"[{index}] {value}" for index, value in enumerate(passages, 1)))


def paid(assets, output, base, key_file, workers):
    from compare import CORPORA, FRESH, sha, tasks_for
    import paired as engine

    protocol = read(output / "protocol.json")
    assert protocol["hashes"][str(Path(__file__))] == sha(Path(__file__))
    assert protocol["hashes"][str(FRESH / "pairs.jsonl")] == sha(FRESH / "pairs.jsonl")
    packets = {}
    for name, fingerprint in read(output / "packets-manifest.json").items():
        path = output / f"{name}-packets.json"
        assert fingerprint == sha(path)
        packets.update(read(path))
    roster = set(protocol["cases"])
    tasks = {case: row[1] for domain in CORPORA for case, row in tasks_for(domain).items() if case in roster}
    assert tasks.keys() == packets.keys() == roster
    for case, bank in packets.items():
        prefix = base[case]["evidence"]
        assert set(bank) == set(ARMS)
        for packet in bank.values():
            assert packet["context"][:len(prefix)] == prefix
            assert 0 <= packet["extra_tokens"] <= EXTRA_TOKENS and len(packet["new_nodes"]) <= 10
    provider = engine.load("local_evidence_provider", assets / "groupmem-v4-flash-0731-20261203/run.py")
    provider.CAP = int(CAP * engine.UNITS)
    provider.peak = lambda now: True
    assert provider.MODEL == protocol["model"] == "deepseek-v4-flash-0731"
    grader = engine.load("local_evidence_grade", assets / "groupmem-update-trails-20261204/paid.py")
    prompts, parser = grader.prompts_and_parser()
    old = engine.load("local_evidence_digest", assets / "groupmem-preview-full-812b83c-20261205/run.py")
    assert old.digest(prompts) == read(FRESH / "protocol.json")["prompts_sha256"]
    budget = assets / "groupmem-verify-candidates-20261210/numbered/audit.json"
    prior = Decimal(read(budget)["cumulative_upper_cny"])
    assert prior + CAP <= TOTAL
    run_protocol = {**protocol, "prior_cny": str(prior), "budget_ledger": sha(budget),
                    "local_protocol": sha(output / "protocol.json"), "packets_sha256": digest(packets)}
    engine.OUT, engine.ARM, engine.CAP, engine.TOTAL = output / "paired", ARMS, CAP, TOTAL
    engine.OUT.mkdir(exist_ok=True)
    engine.freeze(engine.OUT / "protocol.json", run_protocol)
    ready = provider, prompts, parser, tasks, base, packets, run_protocol
    if key_file and not engine.live(ready, key_file, workers, len(tasks)):
        return 2
    assert engine.audit(ready)
    return 0


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--assets", type=Path, required=True)
    cli.add_argument("--output", type=Path, required=True)
    cli.add_argument("--prepare", action="store_true")
    cli.add_argument("--key-file", type=Path)
    cli.add_argument("--workers", type=int, default=12, choices=range(1, 25))
    args = cli.parse_args()
    assets, output = args.assets.resolve(), args.output.resolve()
    sys.path.insert(0, str(assets / "groupmem-contextual-index-20261207"))
    sys.path.insert(0, str(assets / "groupmem-scoped-followup-20261208"))
    from compare import FRESH, load_stream, sha

    path = FRESH / "pairs.jsonl"
    assert sha(path) == read(FRESH / "audit.json")["file_hashes"]["pairs.jsonl"]
    base = {row["case"]: row for row in load_stream(path)}
    output.mkdir(parents=True, exist_ok=True)
    with (output / ".lock").open("a") as guard:
        fcntl.flock(guard, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if args.prepare:
            prepare(assets, output, base)
            return 0
        return paid(assets, output, base, args.key_file, args.workers)


if __name__ == "__main__":
    raise SystemExit(main())
