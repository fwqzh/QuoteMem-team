"""Export per-question verdicts from the audited two-archive replay without publishing message text."""

import argparse
import csv
from hashlib import sha256
import json
from pathlib import Path


RUNS = ("best", "repeat")
FIELDS = ("base_correct", "guarded_correct", "reviewed", "answer_changed", "kept_date", "in_prior_pilot")


def report(folder, output):
    audit = json.loads((folder / "audit.json").read_text())
    assert audit["complete"] == audit["expected"] == 1430
    assert audit["saved_receipts"] == audit["response_replay"]
    for name, stamp in audit["sha256"].items():
        assert sha256((folder / name).read_bytes()).hexdigest() == stamp
    records = {}
    for line in (folder / "pairs.jsonl").read_text().splitlines():
        row = json.loads(line)
        primary, key = row["case"].split("|", 1)
        assert primary in RUNS
        entry = records.setdefault(key, {"case_id": key, "question_type": row["category"]})
        assert row["category"] == entry["question_type"] and primary + "_reviewed" not in entry
        base, candidate = (row["arms"][arm] for arm in ("ordinary", "guarded_recheck"))
        changed = row["changed_answer"]
        assert changed == (base["answer"] != candidate["answer"])
        assert changed or base == candidate
        assert not changed or (row["reviewed"] and row["witness"] and not row["kept_date"])
        values = (base["correct"], candidate["correct"], row["reviewed"], changed, row["kept_date"],
                  row["in_prior_pilot_for_this_primary"])
        entry.update({f"{primary}_{name}": int(value) for name, value in zip(FIELDS, values, strict=True)})
    assert len(records) == 715
    columns = ["case_id", "question_type", *(f"{run}_{key}" for run in RUNS for key in FIELDS)]
    assert all(set(row) == set(columns) for row in records.values())
    with output.open("w", newline="", encoding="utf-8") as stream:
        table = csv.DictWriter(stream, columns, lineterminator="\n")
        table.writeheader()
        table.writerows(records[key] for key in sorted(records))
    for run in RUNS:
        def totals(rows):
            pairs = [(r[run + "_base_correct"], r[run + "_guarded_correct"]) for r in rows]
            return {"n": len(rows), "before": sum(a for a, b in pairs), "after": sum(b for a, b in pairs),
                    "rescues": pairs.count((0, 1)), "regressions": pairs.count((1, 0)),
                    "reviews": sum(r[run + "_reviewed"] for r in rows),
                    "changed": sum(r[run + "_answer_changed"] for r in rows)}
        groups = {"all": list(records.values())}
        for row in records.values():
            groups.setdefault(row["question_type"], []).append(row)
            if row["question_type"] != "abstention":
                groups.setdefault("answerable", []).append(row)
            if not row[run + "_in_prior_pilot"]:
                groups.setdefault("outside_same_archive_pilot", []).append(row)
        print(run, json.dumps({group: totals(rows) for group, rows in groups.items()}, sort_keys=True))
    print("New requests", audit["requests"], "cost upper CNY", audit["run_upper_cny"],
          "remaining", audit["remaining_cny"])


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("folder", type=Path)
    cli.add_argument("output", type=Path)
    args = cli.parse_args()
    report(args.folder, args.output)
