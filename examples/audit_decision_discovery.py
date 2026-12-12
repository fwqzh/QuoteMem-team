"""Count offline suggestion triggers, without questions, answers or model calls."""

import argparse
import json
from pathlib import Path

from quotemem_team.decision_cues import extract_import


def audit(root):
    domains = {}
    for path in sorted((root / "data" / "final").glob("*/synthetic_domain_channels_rolevariants_*.json")):
        channels = json.loads(path.read_text(encoding="utf-8"))
        messages = candidates = 0
        for turns in channels.values():
            for turn in turns:
                messages += 1
                # One post per request. Do not turn unrelated benchmark messages
                # into supporting replies by arbitrarily batching a channel.
                if extract_import(turn["content"]) is not None:
                    candidates += 1
        domains[path.parent.name] = {"messages": messages, "candidates": candidates}
    if not domains:
        raise ValueError("No GroupMemBench domain files under data/final")
    return {"unit": "individual_message", "domains": domains,
            "messages": sum(row["messages"] for row in domains.values()),
            "candidates": sum(row["candidates"] for row in domains.values())}


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("dataset", type=Path)
    print(json.dumps(audit(cli.parse_args().dataset), indent=2))
