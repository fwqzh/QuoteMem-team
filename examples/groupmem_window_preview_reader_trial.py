"""Check whether deeper previews propagate through the normal evidence reader."""

import argparse
from collections import defaultdict
from decimal import Decimal
import fcntl
import json
from pathlib import Path
from random import Random
import sys

from examples.groupmem import CORPORA, REVISION, verified
from examples.groupmem_answer_provenance import MODEL, PROVIDER, answer_prompt, judge_prompt, legacy_digest, pinned_prompts
from examples.groupmem_contrastive_previews_trial import PREVIEWS, original_preview
from examples.groupmem_evidence_inquiry import reader_context
from examples.groupmem_evidence_routes_trial import base, domain_config, read, sha, write
from examples.groupmem_minilm_full import OriginalSupplement
from examples.groupmem_preview_consensus_trial import STARTING
from examples.groupmem_qwen_dense_trial import bge_vectors
from examples.groupmem_reader_coverage_trial import fast_tokenizer, minilm
from examples.groupmem_source_previews import SELECT, PreviewIndex, decode, selection_prompt
from quotemem_team.store import digest


ARMS = ("original", "window")
WINDOW = "groupmem-window-preview-20261210"
LEDGER = "groupmem-context-repeat-20261210"
CAP = Decimal("4.80")
TOTAL = Decimal("850")
SEED = 2026121097
# Five diagnostic misses and one prior blind case with newly visible phrases.
DIAGNOSTIC = frozenset({
    "technology/knowledge_update_11", "technology/knowledge_update_28", "manufacturing/knowledge_update_7",
    "manufacturing/multi_hop_25", "manufacturing/multi_hop_8", "manufacturing/temporal_18",
})


def prepare(args, engine):
    window = args.assets / WINDOW
    plan, proof = read(window / "plan.json"), read(window / "seal.json")
    assert proof["plan"] == sha(window / "plan.json")
    assert read(window / "audit.json")["seal"] == sha(window / "seal.json")
    original_path = args.assets / PREVIEWS
    assert plan["original"] == sha(original_path)
    old = {row["case"]: row for row in map(json.loads, original_path.open())}
    earlier, _ = base(args.assets)
    assert DIAGNOSTIC <= set(plan["diagnostic"]) | set(plan["stratified"])
    roster = defaultdict(list)
    for key in set(plan["stratified"]) - DIAGNOSTIC:
        roster[key.split("/")[-1].rsplit("_", 1)[0]].append(key)
    rng = Random(SEED)
    comparison = {key for group in sorted(roster) for key in rng.sample(sorted(roster[group]), 2)}
    selected = sorted(comparison | DIAGNOSTIC)
    assert len(comparison) == 12 and len(selected) == 18
    rng.shuffle(selected)
    starting = read(args.assets / STARTING)
    latest_full = read(args.assets / "groupmem-best-current-full-20261210" / "protocol.json")
    assert sha(args.assets / STARTING) in latest_full["file_hashes"].values()
    meter = fast_tokenizer(args.assets)
    local_model, local_proof = minilm(args.assets)
    prompts, parser = pinned_prompts(args.dataset_dir)
    tasks, baseline, packets = {}, {}, {}
    paths = {}
    for domain in CORPORA:
        archive, cases = domain_config(args.dataset_dir, domain)
        planned = sorted(cases.keys() & set(selected))
        if not planned:
            continue
        raw = args.dataset_dir / "data" / "final" / domain / f"synthetic_domain_channels_rolevariants_{domain}.json"
        index = PreviewIndex(json.loads(verified(raw, CORPORA[domain][0])))
        nodes = sorted(archive.transcript.by_node)
        whole, _, encoded = bge_vectors(args.assets, domain, nodes, planned, cases)
        relevance = encoded @ whole.T
        supplement = OriginalSupplement(archive, local_model.score)
        for offset, key in enumerate(planned):
            candidate = window / domain.lower() / f"{cases[key].case_id}.json"
            assert sha(candidate) == proof["domains"][domain][key]
            paths[key] = sha(candidate)
            modified = read(candidate)
            assert modified["plan"] == proof["plan"]
            options = modified["arms"]["minilm_spans_visible"]["preview"]
            previews = {"original": old[key]["ids"], "window": options}
            tasks[key] = (cases[key], index, supplement, relevance[offset])
            baseline[key] = {"category": cases[key].category, "correct": earlier[key]["correct"]}
            packets[key] = {arm: [original_preview(archive, entry) for entry in values]
                            for arm, values in previews.items()}
    assert tasks.keys() == packets.keys() == baseline.keys() == set(selected)

    ledger = args.assets / LEDGER
    prior = read(ledger / "audit.json")
    prior_protocol = read(ledger / "protocol.json")
    assert prior["complete"] == prior["expected"] == 48 and prior["response_replay"] == prior["saved_receipts"]
    for file, expected in prior["sha256"].items():
        assert sha(ledger / file) == expected
    spent = Decimal(prior["cumulative_upper_cny"])
    assert spent + CAP <= TOTAL
    provider_path = args.assets / PROVIDER
    assert sha(provider_path) == prior_protocol["file_hashes"]["provider"]
    provider = engine.load("window_reader_pinned_provider", provider_path)
    provider.CAP, provider.peak = int(CAP * engine.UNITS), lambda now: True
    assert provider.MODEL == MODEL and legacy_digest(prompts) == prior_protocol["prompts_sha256"]
    engine.OUT, engine.ARM, engine.CAP, engine.TOTAL = args.output, ARMS, CAP, TOTAL

    def evaluate(key, systems, parse, task, tags, decks, call):
        question, index, enrich, dense = task
        query = question.query.partition(": ")[2]
        initial = starting[key]
        origin = initial["passages"]
        results = {}
        for arm in ARMS if int(digest(key)[0], 16) % 2 else reversed(ARMS):
            request = selection_prompt(query, question.asker, decks[arm])
            reply, end = call(key, "select_" + arm, SELECT, request, False, 1200)
            if decode(reply) is None or end == "length":
                reply, _ = call(key, "select_" + arm + "_retry", SELECT, request + "\nReturn the JSON object only.",
                                False, 1900)
            opened = index.open(decks[arm], reply, query)
            source_ids = [item.node for item in opened]
            passages = []
            for item in opened:
                episode = index.episodes.episodes[index.episodes.membership[item.node]]
                text = item.render()
                passages.append(f"{text}\nConversation phase: {episode.phase}" if episode.phase else text)
            prefix = reader_context(origin, passages, meter, initial["tokens"])
            assert prefix[:3] == origin[:3] and meter(prefix) <= initial["tokens"]
            package = enrich.packet(query, prefix, source_ids, dense, meter)
            context = package["context"]
            canonical = answer_prompt(question, context, paired=False)
            for suffix, thinking in (("", True), ("_retry", False)):
                reply, end = call(key, f"answer_{arm}{suffix}", systems["agent"], canonical, thinking, 8192)
                _, answer = parse["split_reasoning_and_final"](reply)
                if answer and end != "length":
                    break
            else:
                raise ValueError("Incomplete answer")
            canonical = judge_prompt(question, answer)
            for suffix in ("", "_retry"):
                reply, end = call(key, f"judge_{arm}{suffix}", systems["judge"], canonical, False, 2048)
                verdict = parse["parse_judgment"](reply)
                if verdict is not None and end != "length":
                    break
            else:
                raise ValueError("Incomplete verdict")
            results[arm] = {"answer": answer, "correct": verdict, "evidence_sha256": legacy_digest(context),
                            "opened": source_ids, "supplement": package["new_nodes"], "new_sources": len(source_ids),
                            "extra_tokens": package["extra_tokens"]}
        return {"case": key, "category": tags["category"], "baseline_correct": tags["correct"], "arms": results}

    engine.evaluate = evaluate
    protocol = {"cases": selected, "arms": ARMS, "dataset": REVISION, "model": MODEL, "seed": SEED,
                "diagnostic": sorted(DIAGNOSTIC), "stratified": sorted(comparison), "rankings": paths,
                "preview_source": sha(original_path), "prior_ledger": sha(ledger / "audit.json"),
                "local_reranker": local_proof, "prompts_sha256": legacy_digest(prompts), "prior_cny": str(spent),
                "run_cap_cny": str(CAP), "project_cap_cny": str(TOTAL),
                "files": {"provider": sha(provider_path), "wrapper": sha(Path(__file__)),
                          "engine": sha(Path(engine.__file__))}}
    write(args.output / "protocol.json", protocol)
    return provider, prompts, parser, tasks, baseline, packets, protocol


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("mode", choices=("preflight", "live", "audit"))
    for name in ("assets", "dataset-dir", "output"):
        cli.add_argument(f"--{name}", type=Path, required=True)
    cli.add_argument("--key-file", type=Path)
    cli.add_argument("--workers", type=int, default=6, choices=range(1, 9))
    args = cli.parse_args()
    if args.mode == "live" and args.key_file is None:
        cli.error("live mode requires --key-file")
    sys.path.insert(0, str(args.assets.resolve() / "groupmem-scoped-followup-20261208"))
    import paired as engine

    args.output.mkdir(parents=True, exist_ok=True)
    with (args.output / ".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        data = prepare(args, engine)
        n = len(data[-1]["cases"])
        if args.mode == "preflight":
            print(f"Sealed {n} queries and two fresh preview-to-answer paths, upper cost CNY {CAP}.", flush=True)
            return 0
        if args.mode == "live" and not engine.live(data, args.key_file, args.workers, n):
            return 2
        return 0 if engine.audit(data) else 1


if __name__ == "__main__":
    raise SystemExit(main())
