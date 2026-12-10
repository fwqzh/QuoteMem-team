"""Test the frozen semantic clause packets against fresh ordinary answers."""

import argparse
from decimal import Decimal
import fcntl
import json
from pathlib import Path
from random import Random
import sys

from examples.groupmem import CORPORA
from examples.groupmem_depth_selection_trial import baseline_from
from examples.groupmem_evidence_budget_trial import PAID_LIMIT, PROJECT_LIMIT
from examples.groupmem_phrase_paths_trial import freeze, read, sha, tasks_for
from quotemem_team.store import digest


ARMS = ("ordinary", "semantic_excerpt")


def run(assets, output, keyfile, workers):
    import paired as engine

    semantic = read(output / "semantic-protocol.json")
    assert all(sha(Path(path)) == fingerprint for path, fingerprint in semantic["inputs"].items())
    reranked = {}
    for name, fingerprint in read(output / "semantic-decks.json").items():
        path = Path(name)
        assert sha(path) == fingerprint
        reranked.update(read(path))
    diagnostic = set(semantic["diagnostic_cases"])
    sample = set(semantic["sampled_cases"])
    cases = sorted(diagnostic | sample)
    Random(12101242).shuffle(cases)
    assert set(cases) == reranked.keys()
    offline = read(output / "semantic-audit.json")
    assert offline["diagnostic"]["semantic_old_miss"] >= 5
    baseline = baseline_from(assets)
    questions = {case: item for domain in CORPORA for case, (_, item) in tasks_for(domain).items() if case in cases}
    assert questions.keys() == reranked.keys()
    packets = {}
    for case in cases:
        detail = reranked[case]["semantic"]
        prefix = baseline[case]["evidence"]
        packets[case] = {
            "ordinary": {"context": prefix, "new_nodes": [], "extra_tokens": 0},
            "semantic_excerpt": {"context": [*prefix, *detail["extras"]],
                                 "new_nodes": detail["ids"], "extra_tokens": detail["tokens"]},
        }

    previous = assets / "groupmem-depth-selection-20261210/paired/audit.json"
    prior = Decimal(read(previous)["cumulative_upper_cny"])
    assert prior + PAID_LIMIT <= PROJECT_LIMIT
    provider = engine.load("semantic_budget_transport", assets / "groupmem-v4-flash-0731-20261203/run.py")
    provider.CAP = int(PAID_LIMIT * engine.UNITS)
    provider.peak = lambda now: True
    grader = engine.load("semantic_budget_grade", assets / "groupmem-update-trails-20261204/paid.py")
    prompts, parser = grader.prompts_and_parser()
    expected = read(assets / "groupmem-minilm-full-20261210/full/protocol.json")
    old = engine.load("semantic_budget_prompt_hash", assets / "groupmem-preview-full-812b83c-20261205/run.py")
    assert old.digest(prompts) == expected["prompts_sha256"]
    assert provider.MODEL == expected["model"] == "deepseek-v4-flash-0731"
    engine.OUT, engine.ARM, engine.CAP, engine.TOTAL = output / "semantic-paid", ARMS, PAID_LIMIT, PROJECT_LIMIT
    engine.OUT.mkdir(exist_ok=True)
    protocol = {
        "model": provider.MODEL, "cases": cases, "arms": list(ARMS), "prior_cny": str(prior),
        "cap_cny": str(PAID_LIMIT), "baseline_ledger_sha256": sha(previous),
        "diagnostic_cases": sorted(diagnostic), "sampled_cases": sorted(sample),
        "diagnostic_selection": "all cases with an absent reader phrase and a matching candidate original",
        "reference_free_packing": True, "packets_sha256": digest(packets),
        "semantic_protocol_sha256": sha(output / "semantic-protocol.json"),
        "source_sha256": sha(Path(__file__)), "prompts_sha256": old.digest(prompts),
    }
    engine.freeze(engine.OUT / "protocol.json", protocol)
    framed = provider, prompts, parser, questions, baseline, packets, protocol
    if keyfile is not None and not engine.live(framed, keyfile, workers, len(cases)):
        return 2
    assert engine.audit(framed)

    from measure import pair_metrics

    rows = engine.load_stream(engine.OUT / "pairs.jsonl")
    assert {row["case"] for row in rows} == set(cases) and len(rows) == len(cases)
    comparison = {}
    for name, cohort in (("known_candidate_source", diagnostic), ("question_sample", sample)):
        group = [row for row in rows if row["case"] in cohort]
        pairs = [(row["arms"]["ordinary"]["correct"], row["arms"]["semantic_excerpt"]["correct"]) for row in group]
        comparison[name] = {"n": len(pairs), "ordinary": sum(a for a, _ in pairs),
                            "semantic_excerpt": sum(b for _, b in pairs), **pair_metrics(pairs)}
    comparison["overlap"] = len(diagnostic & sample)
    comparison["cost"] = {key: value for key, value in read(engine.OUT / "audit.json").items()
                          if key in ("run_upper_cny", "cumulative_upper_cny", "remaining_cny")}
    freeze(output / "semantic-answer-comparison.json", comparison)
    print(json.dumps(comparison, indent=2), flush=True)
    return 0


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--assets", type=Path, required=True)
    cli.add_argument("--output", type=Path, required=True)
    cli.add_argument("--key-file", type=Path)
    cli.add_argument("--workers", type=int, default=16, choices=range(1, 25))
    args = cli.parse_args()
    assets, output = args.assets.resolve(), args.output.resolve()
    sys.path.insert(0, str(assets / "groupmem-selection-fusion-20261208"))
    sys.path.insert(0, str(assets / "groupmem-scoped-followup-20261208"))
    with (output / ".lock").open("a") as guard:
        fcntl.flock(guard, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return run(assets, output, args.key_file, args.workers)


if __name__ == "__main__":
    raise SystemExit(main())
