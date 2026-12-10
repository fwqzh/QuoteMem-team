"""Locate missing decision evidence inside and beyond the pinned dense ranks."""

import argparse
from collections import Counter, defaultdict
from decimal import Decimal
import fcntl
from functools import partial
from pathlib import Path
from statistics import mean
import sys

from examples.groupmem import CORPORA
from examples.groupmem_bge_segments import render_selection
from examples.groupmem_bridges import SEARCH_NOISE
from examples.groupmem_claim_review import ReviewSources
from examples.groupmem_evidence_routes_trial import base, domain_config, read, sha, write
from examples.groupmem_reader_coverage_trial import fast_tokenizer
from examples.groupmem_witness_ablation import AUDITOR, SELECTOR, select
from quotemem_team.search import terms
from quotemem_team.store import digest


PREVIOUS = "groupmem-witness-ablation-20261210"
RANKS = "groupmem-bge-segments-20261210"
CAP = Decimal("13.50")
TOTAL = Decimal("750")
SOURCE_LIMIT = 240
SOURCE_TOKENS = 48_000
APPEND_TOKENS = 2_000
ARMS = ("ordinary", "question_bank", "reference_bank", "reference_outside")


def outside_rank(index, question, reference, exclude):
    """Search for audit witnesses using reference wording, outside the dense bank."""
    question_terms = terms(question) - SEARCH_NOISE
    answer_terms = terms(reference) - SEARCH_NOISE
    overlap = index.scores(question_terms | answer_terms)
    answer_specific = index.scores(answer_terms - question_terms)
    return sorted((node for node in overlap if node not in exclude),
                  key=lambda node: (-(overlap[node] + answer_specific.get(node, 0)), node))[:SOURCE_LIMIT]


def source_packet(archive, nodes, measure):
    kept = nodes[:SOURCE_LIMIT]
    rendered = [render_selection(archive, node)[0] for node in kept]
    if measure(rendered) > SOURCE_TOKENS:
        choices = list(zip(kept, rendered, strict=True))
        rendered, kept = [], []
        for node, passage in choices:
            if measure([*rendered, passage]) <= SOURCE_TOKENS:
                kept.append(node)
                rendered.append(passage)
    assert len(set(kept)) == len(kept)
    inventory = {f"E{number}": {"node": node, "text": text}
                 for number, (node, text) in enumerate(zip(kept, rendered, strict=True), 1)}
    return inventory, measure(rendered)


def prepare(args, engine):
    archived, baseline_file = base(args.assets)
    witness = args.assets / PREVIOUS / "paired"
    prior_audit = read(witness / "audit.json")
    for file, expected in prior_audit["sha256"].items():
        assert sha(witness / file) == expected
    assert prior_audit["complete"] == 107 and prior_audit["response_replay"] == prior_audit["saved_receipts"]
    prior_pairs = {row["case"]: row for row in engine.load_stream(witness / "pairs.jsonl")}
    targets = {case for case, row in prior_pairs.items()
               if not archived[case]["correct"] and row["selection"]["reference_assisted"]["status"] != "complete"}
    assert len(targets) == 30
    prior = Decimal(prior_audit["cumulative_upper_cny"])
    assert prior + CAP <= TOTAL
    measure = fast_tokenizer(args.assets)
    tasks, packets, sources, totals = {}, {}, {}, defaultdict(list)
    for domain in CORPORA:
        archive, questions = domain_config(args.dataset_dir, domain)
        resolver = ReviewSources(archive)
        target = args.assets / RANKS / domain.lower()
        desc = read(target / "ranks-audit.json")
        assert desc["ranks_sha256"] == sha(target / "ranks.json")
        sources[domain] = desc["ranks_sha256"]
        ranks = read(target / "ranks.json")
        for case in sorted(targets & questions.keys()):
            question = questions[case]
            query = question.query.partition(": ")[2]
            tasks[case] = {"question": query, "asking_user_id": question.asker, "answer": question.answer}
            row = archived[case]
            prefix = row["evidence"]
            assert measure(prefix) == row["reader_tokens"]
            pointers = {f"R{number}": {"node": answer["node"], "text": f"{answer['head']}\n{answer['body']}"}
                        for number, answer in enumerate(resolver.packets(prefix), 1)}
            visible = {item["node"] for item in pointers.values()} | set(row["opened"])
            dense = ranks[case]["complete"]
            assert len(dense) == len(set(dense)) == SOURCE_LIMIT and not set(dense) & visible
            alternate = outside_rank(archive.transcript, query, question.answer, visible | set(dense))
            banks = {}
            for label, nodes in (("dense", dense), ("outside", alternate)):
                packet, tokens = source_packet(archive, nodes, measure)
                banks[label] = packet
                totals[label + "_sources"].append(len(packet))
                totals[label + "_tokens"].append(tokens)
            packets[case] = {"context": prefix, "retained": pointers, "banks": banks,
                             "prior_status": prior_pairs[case]["selection"]["reference_assisted"]["status"]}
    assert tasks.keys() == packets.keys() == targets
    provider_path = args.assets / "groupmem-v4-flash-0731-20261203/run.py"
    grader_path = args.assets / "groupmem-update-trails-20261204/paid.py"
    provider = engine.load("missing_update_provider", provider_path)
    provider.CAP, provider.peak = int(CAP * engine.UNITS), lambda now: True
    prompts, parser = engine.load("missing_update_grader", grader_path).prompts_and_parser()
    hasher = engine.load("missing_update_fingerprint", args.assets / "groupmem-preview-full-812b83c-20261205/run.py")
    previous = read(args.assets / "groupmem-minilm-full-20261210/full/protocol.json")
    assert provider.MODEL == previous["model"] and hasher.digest(prompts) == previous["prompts_sha256"]
    protocol = {
        "cases": sorted(targets), "arms": ARMS, "model": provider.MODEL,
        "prior_cny": str(prior), "run_cap_cny": str(CAP), "project_cap_cny": str(TOTAL),
        "baseline_sha256": sha(baseline_file), "prior_audit_sha256": sha(witness / "audit.json"),
        "source_ranks_sha256": sources, "packets_sha256": digest(packets),
        "prompts_sha256": previous["prompts_sha256"], "source_tokens": SOURCE_TOKENS, "append_tokens": APPEND_TOKENS,
        "mean_source_size": {key: round(mean(values), 1) for key, values in totals.items()},
        "files_sha256": {str(path): sha(path) for path in (Path(__file__), provider_path, grader_path)},
        "selection": "prior incorrect update questions with incomplete reference-assisted evidence audit",
        "reference_use": "outside-bank lexical ranking and reference audits only, plus final judge",
    }
    engine.OUT, engine.ARM, engine.CAP, engine.TOTAL = args.output / "paired", ARMS, CAP, TOTAL
    engine.OUT.mkdir(exist_ok=True)
    write(engine.OUT / "protocol.json", protocol)
    print(f"Sealed {len(targets)} diagnostic cases. Mean evidence bank sizes: {protocol['mean_source_size']}.", flush=True)
    return provider, prompts, parser, tasks, archived, packets, protocol


def evaluate(standard, measure, case, prompts, parser, item, baseline, packet, call):
    prefix = packet["context"]
    start = measure(prefix)
    ordinary = {"context": prefix, "new_nodes": [], "extra_tokens": 0}
    inputs = {arm: ordinary for arm in ARMS}
    choices = {}
    question = f"Asking user: {item['asking_user_id']}\nQuestion: {item['question']}"
    scoped = (
        "Use the retained context to resolve the question. Select new originals only when they add "
        "a missing statement about the requested issue. Do not treat an adjacent event or an old proposal as "
        "a revision. If retained evidence is sufficient without new originals, only cite retained IDs. "
    )
    for arm, family in (("question_bank", "dense"), ("reference_bank", "dense"), ("reference_outside", "outside")):
        kept = packet["retained"]
        candidates = packet["banks"][family]
        inventory = {**kept, **candidates}
        uses_reference = arm != "question_bank"
        shown = question
        if uses_reference:
            shown += f"\nReference statement to audit: {item['answer']}"
        for header, rows in (("Retained context", kept), ("New candidate originals", candidates)):
            shown += f"\n\n{header}:\n" + "\n\n".join(f"{key} {row['text']}" for key, row in rows.items())
        raw, end = call(case, "select_" + arm, scoped + (AUDITOR if uses_reference else SELECTOR), shown, False, 640)
        status, labels = select(raw, inventory) if end != "length" else ("truncated", ())
        added = []
        nodes = []
        if status == "complete":
            for key in labels:
                if key in candidates:
                    entry = candidates[key]
                    if measure([*prefix, *added, entry["text"]]) - start <= APPEND_TOKENS:
                        added.append(entry["text"])
                        nodes.append(entry["node"])
        choices[arm] = {"status": status, "selected_new": sum(key in candidates for key in labels),
                        "appended": nodes}
        if added:
            inputs[arm] = {"context": [*prefix, *added], "new_nodes": nodes,
                           "extra_tokens": measure([*prefix, *added]) - start}
    result = standard(case, prompts, parser, item, baseline, inputs, call)
    result["selection"] = choices
    result["previous_status"] = packet["prior_status"]
    return result


def report(engine, args):
    from measure import pair_metrics

    groups = defaultdict(list)
    for row in engine.load_stream(engine.OUT / "pairs.jsonl"):
        for name in ("all", row["previous_status"], row["case"].split("/")[0]):
            groups[name].append(row)
    result = {}
    for label, rows in groups.items():
        fresh = [row["arms"]["ordinary"]["correct"] for row in rows]
        arms = {arm: [row["arms"][arm]["correct"] for row in rows] for arm in ARMS}
        result[label] = {
            "n": len(rows), "scores": {arm: sum(flags) for arm, flags in arms.items()},
            "selection_status": {arm: dict(Counter(row["selection"][arm]["status"] for row in rows))
                                 for arm in ARMS[1:]},
            "appended": {arm: sum(bool(row["selection"][arm]["appended"]) for row in rows) for arm in ARMS[1:]},
            "bank_or_outside": sum(row["arms"]["reference_bank"]["correct"]
                                   or row["arms"]["reference_outside"]["correct"] for row in rows),
            "vs_ordinary": {arm: pair_metrics(list(zip(fresh, arms[arm], strict=True))) for arm in ARMS[1:]},
        }
    write(args.output / "comparisons.json", result)
    print(result["all"], flush=True)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("mode", choices=("preflight", "live", "audit"))
    for name in ("assets", "dataset-dir", "output"):
        cli.add_argument(f"--{name}", type=Path, required=True)
    cli.add_argument("--workers", type=int, choices=range(1, 13), default=7)
    cli.add_argument("--key-file", type=Path)
    args = cli.parse_args()
    if args.mode == "live" and args.key_file is None:
        cli.error("live mode requires --key-file")
    args.output.mkdir(parents=True, exist_ok=True)
    for name in ("groupmem-selection-fusion-20261208", "groupmem-scoped-followup-20261208"):
        sys.path.insert(0, str(args.assets.resolve() / name))
    import paired as engine

    with (args.output / ".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        frame = prepare(args, engine)
        engine.evaluate = partial(evaluate, engine.evaluate, fast_tokenizer(args.assets))
        if args.mode == "preflight":
            return 0
        if args.mode == "live" and not engine.live(frame, args.key_file, args.workers, len(frame[-1]["cases"])):
            return 2
        if not engine.audit(frame):
            return 1
        audit = read(engine.OUT / "audit.json")
        assert audit["response_replay"] == audit["saved_receipts"]
        report(engine, args)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
