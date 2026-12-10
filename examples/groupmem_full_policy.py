"""Freeze a full-replay policy from a small matched-reader comparison."""

import argparse
from pathlib import Path

from examples.groupmem_evidence_routes_trial import read, sha, write


RULE = {
    "cases": 48,
    "knowledge_update_cases": 32,
    "minimum_net_gain": 3,
    "minimum_net_update_gain": 1,
    "tie_order": ["event", "revision"],
    "fallback": "ordinary",
}


def select(pilot, rule):
    audit_path = pilot / "audit.json"
    audit = read(audit_path)
    assert audit["complete"] == audit["expected"] == rule["cases"]
    assert audit["response_replay"] == audit["saved_receipts"]
    for filename, fingerprint in audit["sha256"].items():
        assert fingerprint == sha(pilot / filename)
    full, updates = (audit["groups"][name] for name in ("all", "knowledge_update"))
    assert full["n"] == rule["cases"] and updates["n"] == rule["knowledge_update_cases"]
    candidates = {
        policy: {"all": full[policy], "knowledge_update": updates[policy]}
        for policy in (rule["fallback"], *rule["tie_order"])
    }
    ordinary = candidates[rule["fallback"]]
    eligible = [
        policy for policy in rule["tie_order"]
        if candidates[policy]["all"] - ordinary["all"] >= rule["minimum_net_gain"]
        and candidates[policy]["knowledge_update"] - ordinary["knowledge_update"] >= rule["minimum_net_update_gain"]
    ]
    choice = max(eligible, key=lambda policy: (
        candidates[policy]["all"], candidates[policy]["knowledge_update"],
    ), default=rule["fallback"])
    protocol = read(pilot / "protocol.json")
    return {"policy": choice, "scores": candidates, "pilot_cases": protocol["cases"],
            "pilot_audit": sha(audit_path), "pilot_protocol": sha(pilot / "protocol.json"), "rule": rule}


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("stage", choices=("freeze", "select"))
    cli.add_argument("--pilot", type=Path, required=True)
    cli.add_argument("--output", type=Path, required=True)
    args = cli.parse_args()
    args.output.mkdir(exist_ok=True, parents=True)
    rule_path = args.output / "selection-rule.json"
    if args.stage == "freeze":
        if (args.pilot / "audit.json").exists() and not rule_path.exists():
            raise ValueError("Freeze the selection rule before completing the pilot")
        write(rule_path, RULE)
    else:
        choice = select(args.pilot, read(rule_path))
        write(args.output / "selected-policy.json", choice)
        print(choice["policy"], choice["scores"], flush=True)


if __name__ == "__main__":
    main()
