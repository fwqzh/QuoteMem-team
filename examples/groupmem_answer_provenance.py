"""Audit archived answer request parity and the prior exposure of new source evidence."""

import argparse
import ast
from collections import Counter
from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path
from types import SimpleNamespace
import sys
from typing import Optional, Tuple

from examples.groupmem import CORPORA, REVISION, verified
from examples.groupmem_answer_entailment_trial import CONTEXTS, OLDER, PORTFOLIO
from examples.groupmem_bge_segments import render_selection
from examples.groupmem_claim_review import ReviewSources
from examples.groupmem_evidence_routes_trial import domain_config, read, sha, write
from examples.groupmem_judge import UPSTREAM
from examples.groupmem_question_contract import EVIDENCE_NOTE, annotate_answer_request
from quotemem_team.store import digest


MODEL = "deepseek-v4-flash-0731"
STREAMS = {
    "historical_best": "groupmem-minilm-full-20261210/full",
    "december_8": OLDER,
    "rewritten": "groupmem-best-full-20261210",
    "paired": PORTFOLIO,
}
REVISION_RANKS = "groupmem-revision-discourse-joint-20261210"
SCOPE_RANKS = "groupmem-scope-event-residual-20261210"
PROVIDER = "groupmem-v4-flash-0731-20261203/run.py"


@dataclass(frozen=True)
class Run:
    rows: dict
    receipts: dict
    proof: dict
    paired: bool

    def call(self, case, stage, system, user, thinking, limit):
        request = [case, stage, system, user, thinking, limit]
        key = digest(request) if self.paired else legacy_digest(request)
        result = self.receipts.get(key)
        if result is None:
            return None
        assert result["case"] == case and result["stage"] == stage
        if self.paired:
            return result["reply"], result["end"]
        return result["text"], result["finish"]


def legacy_digest(data):
    return sha256(json.dumps(data, ensure_ascii=False).encode()).hexdigest()


def load_run(path, prompts, *, paired=False):
    audit, protocol = read(path / "audit.json"), read(path / "protocol.json")
    checksums = audit["sha256" if paired else "file_hashes"]
    proof = {}
    for name in ("pairs.jsonl", "requests.jsonl"):
        proof[name] = sha(path / name)
        if checksums[name] != proof[name]:
            raise ValueError(f"Failed to verify {path / name}")
    proof["protocol.json"] = sha(path / "protocol.json")
    assert proof["protocol.json"] == (checksums["protocol.json"] if paired else audit["protocol_sha256"])
    assert protocol["model"] == MODEL and protocol["prompts_sha256"] == legacy_digest(prompts)
    provider, = {value for name, value in protocol["file_hashes"].items() if name.endswith(PROVIDER)}
    proof["provider"] = provider
    if "answer_note_sha256" in protocol:
        assert protocol["answer_note_sha256"] == legacy_digest(EVIDENCE_NOTE)
    assert protocol["dataset" if paired else "dataset_commit"] == REVISION
    rows = [json.loads(line) for line in (path / "pairs.jsonl").read_text().splitlines()]
    records = [json.loads(line) for line in (path / "requests.jsonl").read_text().splitlines()]
    by_case = {row["case"]: row for row in rows}
    receipts = {row["hash" if paired else "stamp"]: row for row in records}
    assert len(by_case) == len(rows) == 715 and len(receipts) == len(records)
    assert set(by_case) == set(protocol["cases"])
    return Run(by_case, receipts, proof, paired)


def pinned_prompts(dataset):
    sources = {name: verified(dataset / name, blob) for name, blob in UPSTREAM.items()}
    syntax = ast.parse(sources["baselines/rag_common/eval_lib.py"])
    names = {"extract_final", "parse_judgment", "split_reasoning_and_final"}
    syntax.body = [node for node in syntax.body if isinstance(node, ast.FunctionDef) and node.name in names]
    parser = {"Optional": Optional, "Tuple": tuple}
    exec(compile(syntax, "GroupMemBench parser", "exec"), parser)
    return ({stage: sources[f"prompts/hipporag_{stage}_system.txt"].decode().strip()
             for stage in ("agent", "judge")}, parser)


def answer_prompt(case, evidence, *, paired):
    separator = "\n" if paired else "\n\n"
    prefix = f"Asking user: {case.asker}{separator}" if case.asker else ""
    joined = "\n\n".join(f"[{index}] {text}" for index, text in enumerate(evidence, 1))
    return (f"{prefix}Question:\n{case.query.partition(': ')[2]}\n\nRetrieved passages:\n{joined}\n\n"
            "Answer the question using the retrieved passages.")


def judge_prompt(case, answer):
    return f"Question:\n{case.query.partition(': ')[2]}\n\nGold Answer:\n{case.answer}\n\nAgent Answer:\n{answer}\n"


def resolve(run, key, arms, role, system, user, record, parse):
    """Use the first complete original reply from an arm or an exact reuse."""
    prefix = "answer" if role == "agent" else "judge"
    for arm in arms:
        stage = f"{prefix}_{arm}" if arm else prefix
        for attempt in (0, 1):
            thinking = role == "agent" and attempt == 0
            if role == "agent":
                limit = 8192
            else:
                limit = 4096 if attempt and run.paired else 2048
            name = f"{stage}_retry" if attempt else stage
            saved = run.call(key, name, system, user, thinking, limit)
            if saved is None:
                break
            response, finish = saved
            output = parse(response)
            if finish == "length" or (not output if role == "agent" else output is None):
                continue
            expected = record["answer" if role == "agent" else "correct"]
            if output != expected:
                raise ValueError(f"{role} receipt disagrees with the stored result for {key}")
            return digest([MODEL, system, user, thinking, limit])
    raise ValueError(f"No complete {role} request reconstructed for {key}")


def verify_answer(run, key, arms, case, context, record, prompts, parser):
    user = answer_prompt(case, context, paired=run.paired)
    if note := record.get("question_notes"):
        user = annotate_answer_request(case.query.partition(": ")[2], user, SimpleNamespace(render=lambda: note))
    expected_context = digest(context) if run.paired else legacy_digest(context)
    assert expected_context == record["evidence_sha256"]
    answer_id = resolve(run, key, arms, "agent", prompts["agent"], user, record,
                        lambda text: parser["split_reasoning_and_final"](text)[1])
    judge_id = resolve(run, key, arms, "judge", prompts["judge"], judge_prompt(case, record["answer"]),
                       record, parser["parse_judgment"])
    return {"answer_request": answer_id, "judge_request": judge_id}


def verified_rank_data(assets, baseline):
    root = assets / REVISION_RANKS
    seal = root / "seal.json"
    ranking_file = root / "packets.json"
    assert read(seal)["baseline"] == baseline and read(seal)["packets"] == sha(ranking_file)
    scope_root = assets / SCOPE_RANKS
    scope = read(scope_root / "seal.json")
    assert scope["baseline"] == baseline
    return read(ranking_file), scope, {"revision_seal": sha(seal), "scope_seal": sha(scope_root / "seal.json")}


def compare_case(traces, evidence, baseline, ordinary):
    left, right = traces["historical_best"], traces["ordinary"]
    return {
        "same_context": evidence["historical_best"] == evidence["ordinary"],
        "same_answer_request": left["answer_request"] == right["answer_request"],
        "same_answer": baseline["answer"] == ordinary["answer"],
        "same_judge_request": left["judge_request"] == right["judge_request"],
        "rescued": not baseline["correct"] and ordinary["correct"],
        "regressed": baseline["correct"] and not ordinary["correct"],
    }


def candidate_exposure(resolver, candidates, refs, evidence, outcomes, contains):
    exposure = {}
    for node in candidates:
        source_refs = {phrase: ids for phrase, ids in refs.items() if node in ids}
        visibility = {}
        for name, parts in evidence.items():
            exact = any(entry["node"] == node and contains((entry["body"],), source_refs)
                        for entry in resolver.packets(parts))
            visibility[name] = {"source_visible": exact, "correct": outcomes[name]["correct"]}
        exposure[node] = visibility
    return exposure


def audit(args):
    from measure import contains, literal_evidence

    prompts, parser = pinned_prompts(args.dataset_dir)
    runs = {name: load_run(args.assets / folder, prompts, paired=name == "paired") for name, folder in STREAMS.items()}
    provider = sha(args.assets / PROVIDER)
    assert all(run.proof["provider"] == provider for run in runs.values())
    baseline = runs["historical_best"].proof["pairs.jsonl"]
    rbank, sbank, rank_pins = verified_rank_data(args.assets, baseline)
    event_root = args.assets / CONTEXTS
    event_file = event_root / "packets.json"
    event_seal = read(event_root / "seal.json")
    assert event_seal["baseline"] == baseline and event_seal["packets"] == sha(event_file)
    packets = read(event_file)
    case_audit, judge_cases, exposures = {}, {}, {}
    summary, evidence_summary = Counter(), Counter()
    for domain in CORPORA:
        archive, cases = domain_config(args.dataset_dir, domain)
        sfile = args.assets / SCOPE_RANKS / f"{domain.lower()}.json"
        assert sbank["domains"][domain]["ranked"] == sha(sfile)
        scoped = read(sfile)
        task = {key: (domain, {"question": case.query.partition(": ")[2], "answer": case.answer})
                for key, case in cases.items()}
        references = literal_evidence(archive, cases, task)
        resolver = ReviewSources(archive)
        for key, case in cases.items():
            records = {name: run.rows[key] for name, run in runs.items() if not run.paired}
            prefix = records["historical_best"]["evidence"]
            chosen = packets[key]["linked_event"]["selected"]
            event_rows = [render_selection(archive, entry["node"])[0] for entry in chosen]
            records.update(runs["paired"].rows[key]["arms"])
            evidence = {name: records[name]["evidence"] for name in records if name in runs}
            evidence.update(ordinary=prefix, linked_event=[*prefix, *event_rows])
            assert records["linked_event"]["new_sources"] == len(event_rows)
            traces = {}
            for name, record in records.items():
                if name in runs:
                    run, fallback = runs[name], ("",)
                else:
                    other = "ordinary" if name == "linked_event" else "linked_event"
                    run, fallback = runs["paired"], (name, other)
                traces[name] = verify_answer(run, key, fallback, case, evidence[name], record, prompts, parser)
            flags = compare_case(traces, evidence, records["historical_best"], records["ordinary"])
            summary.update({name: enabled for name, enabled in flags.items()})
            summary["ordinary_correct"] += records["ordinary"]["correct"]
            summary["best_correct"] += records["historical_best"]["correct"]
            if records["historical_best"]["correct"] != records["ordinary"]["correct"] and flags["same_judge_request"]:
                summary["same_judge_flips"] += 1
            groups = {}
            for name, ids in traces.items():
                group = groups.setdefault(ids["judge_request"], {})
                group[name] = records[name]["correct"]
            repeated = [g for g in groups.values() if len(g) > 1]
            conflicts = [g for g in repeated if len(set(g.values())) > 1]
            judge_cases[key] = {"reused_arm_included": repeated, "disagreed": conflicts}
            independent = [{k: v for k, v in g.items() if k != "linked_event" or "ordinary" not in g}
                           for g in repeated]
            summary["cases_with_repeated_judge_request"] += any(len(g) > 1 for g in independent)
            summary["cases_with_judge_disagreement"] += bool(conflicts)
            case_audit[key] = {"comparison": flags, "requests": traces}
            refs = references[key]
            if not refs or records["historical_best"]["correct"] or contains(prefix, refs):
                continue
            matching = set().union(*refs.values())
            prior = set(rbank[key]["event"]["packed"])
            if prior & matching:
                continue
            candidate_sources = set(rbank[key]["event_plus_revision"]["packed"])
            for arm in ("event_plus_residual", "scope_event_full"):
                candidate_sources.update(scoped[key][arm]["packed"])
            selected = sorted(matching.intersection(candidate_sources))
            if not selected:
                continue
            result = candidate_exposure(resolver, selected, refs, evidence, records, contains)
            exposures[key] = result
            evidence_summary["cases"] += 1
            entries = [item for per_source in result.values() for item in per_source.values()]
            evidence_summary["visible_in_any_archived_reader"] += any(item["source_visible"] for item in entries)
            evidence_summary["correct_with_exact_source_visible"] += any(
                item["source_visible"] and item["correct"] for item in entries
            )
            evidence_summary["correct_without_exact_source_visible"] += any(
                item["correct"] and not item["source_visible"] for item in entries
            )
        print(domain, len(cases), "request pairs and source exposure audited", flush=True)
    assert len(case_audit) == 715
    provenance = {"streams": {name: run.proof for name, run in runs.items()},
                  "event_seal": sha(event_root / "seal.json"), **rank_pins}
    write(args.output / "request-parity.json", {"groups": summary, "cases": case_audit,
                                                "judge_comparisons": judge_cases, "inputs": provenance,
                                                "api_calls": 0})
    write(args.output / "source-exposures.json", {"groups": evidence_summary, "cases": exposures,
                                                  "inputs": provenance, "api_calls": 0})
    print("Requests", dict(summary), "Source exposure", dict(evidence_summary), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset-dir", type=Path, required=True)
    parser.add_argument("--assets", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    sys.path.insert(0, str(args.assets / "groupmem-selection-fusion-20261208"))
    audit(args)


if __name__ == "__main__":
    main()
