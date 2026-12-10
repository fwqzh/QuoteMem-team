"""Evaluate the calendar safeguard offline with the exact first-stage requests and verdicts."""

import argparse
from collections import Counter
import csv
from pathlib import Path
import sys

from examples import groupmem_calendar_safe_guard as policy
from examples.groupmem_evidence_routes_trial import read, sha, write
from examples.groupmem_guarded_full_replay import prepare
from quotemem_team.store import digest


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    for name in ("assets", "dataset-dir", "audited-run", "output"):
        cli.add_argument("--" + name, required=True, type=Path)
    args = cli.parse_args()
    args.assets = args.assets.resolve()
    destination = args.output
    destination.mkdir(exist_ok=True, parents=True)
    args.output = args.audited_run
    sys.path.insert(0, str(args.assets / "groupmem-scoped-followup-20261208"))
    import paired as engine

    audit = read(args.audited_run / "audit.json")
    assert audit["complete"] == audit["expected"] == 1430 and audit["saved_receipts"] == audit["response_replay"]
    for name, stamp in audit["sha256"].items():
        assert sha(args.audited_run / name) == stamp
    _, _, _, tasks, baseline, packets, _ = prepare(args, engine)
    receipts = {r["hash"]: (r["reply"], r["end"]) for r in engine.load_stream(args.audited_run / "requests.jsonl")}
    original_pairs = {r["case"]: r for r in engine.load_stream(args.audited_run / "pairs.jsonl")}
    assert tasks.keys() == original_pairs.keys()
    export, counts = {}, {}
    for composite in sorted(tasks):
        primary, case = composite.split("|", 1)
        question, asker, _ = tasks[composite]
        alternatives, sources, old_requests, _ = packets[composite]
        def replay(stage, system, user, thinking, limit):
            old_stage = stage.replace("guarded_recheck", "original_recheck", 1) if primary == "best" else stage
            old_key = digest([case, old_stage, system, user, thinking, limit])
            if old_key in old_requests:
                return old_requests[old_key]
            return receipts[digest([composite, stage, system, user, thinking, limit])]

        prior = original_pairs[composite]
        draft = baseline[composite]["answer"]
        decision = policy.review_disputed_fact(question, asker, draft, alternatives, sources, replay)
        calendar = policy.calendar_request(question)
        chosen = prior["arms"]["ordinary" if calendar else "guarded_recheck"]
        assert decision.answer == chosen["answer"]
        assert decision.reviewed == (prior["reviewed"] and not calendar)
        if decision.source:
            assert [decision.source, decision.quote] == prior["witness"]
        entry = export.setdefault(case, {"case_id": case, "question_type": prior["category"]})
        old, guarded, new = (prior["baseline_correct"], prior["arms"]["guarded_recheck"]["correct"], chosen["correct"])
        entry.update({primary + "_base": int(old), primary + "_first_guard": int(guarded),
                      primary + "_calendar_guard": int(new), primary + "_reviewed": int(decision.reviewed),
                      primary + "_answer_changed": int(decision.answer != draft)})
        for group in ["all", prior["category"]] + ([] if prior["category"] == "abstention" else ["answerable"]):
            counts.setdefault(primary, {}).setdefault(group, Counter()).update({
                "n": 1, "base": old, "candidate": new, "gained": new and not old, "lost": old and not new,
                "changed": decision.answer != draft, "reviewed": decision.reviewed})
    assert len(export) == 715
    with (destination / "verdicts.csv").open("w", newline="") as f:
        table = csv.DictWriter(f, list(next(iter(export.values()))), lineterminator="\n")
        table.writeheader()
        table.writerows(export[k] for k in sorted(export))
    summary = {"groups": counts, "observations": len(tasks), "api_requests": 0, "cost_cny": 0,
               "verdicts_csv_sha256": sha(destination / "verdicts.csv"),
               "source_audit_sha256": sha(args.audited_run / "audit.json"), "policy_sha256": sha(Path(policy.__file__)),
               "driver_sha256": sha(Path(__file__)), "timing": "calendar rule chosen after first full archive replay"}
    write(destination / "audit.json", summary)
    for k,groups in counts.items():
        for kind in ("all", "abstention", "answerable", "temporal"):
            print(k, kind, dict(groups[kind]))


if __name__ == "__main__":
    main()
