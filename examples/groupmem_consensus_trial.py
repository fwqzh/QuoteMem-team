"""Evaluate answer agreement across frozen, independently scored memory routes."""

import argparse
from collections import defaultdict
from pathlib import Path
import json
import sys

from examples.groupmem_candidate_evidence import normalized_answer
from examples.groupmem_claim_review import ReviewSources
from examples.groupmem_consensus import Candidate, choose


FAMILIES = {
    "previous": "selective", "current": "selective", "interpretation": "selective",
    "channel": "day", "enhanced": "update", "original": "update", "first": "earliest",
}
ORDER = tuple(FAMILIES)
MODES = ("exact", "family", "source")


def read(path):
    return json.loads(path.read_text())


def replay(assets, output):
    from compare import CORPORA, EpisodeIndex, FRESH, load_stream, pair_metrics, sha, tasks_for, verified, write
    from paired import freeze, load

    prior = assets / "groupmem-independent-candidate-evidence-20261209"
    study = load("consensus_archived", prior / "run.py")
    stored, latest = study.extract_answers()
    extra = assets / "groupmem-best-full-20261210"
    extra_audit = read(extra / "audit.json")
    assert sha(extra / "pairs.jsonl") == extra_audit["file_hashes"]["pairs.jsonl"]
    extra_answers = {row["case"]: row for row in load_stream(extra / "pairs.jsonl")}
    assert extra_answers.keys() == latest.keys() and sum(row["correct"] for row in extra_answers.values()) == 461
    assert stored.keys() == latest.keys()
    labels = load("consensus_fingerprints", study.OLD_BEST / "run.py")
    tokenizer = FRESH / "tokenizer.zip"
    window = load("consensus_counter", assets / "groupmem-conversation-windows-20261205/prepare.py")
    count = window.counter(tokenizer)
    measure = lambda passages: count("\n\n".join(f"[{index}] {part}" for index, part in enumerate(passages, 1)))
    archive = {
        "source_sha256": sha(Path(__file__)),
        "policy_sha256": sha(Path("examples/groupmem_consensus.py")),
        "archived_reader": sha(prior / "run.py"), "extra_reader": sha(extra / "pairs.jsonl"),
        "input_archives": {str(path): sha(path) for path in (
            FRESH / "pairs.jsonl", study.OLD_BEST / "pairs.jsonl", study.CHANNEL / "results.jsonl",
            study.OLDER_PAIRS / "pairs.jsonl", study.EARLIEST / "results.jsonl", tokenizer,
        )},
        "cases": sorted(stored), "fallback": "previous", "families": FAMILIES, "modes": list(MODES),
        "note": "frozen historical outputs; independent source IDs recovered where available",
        "promotion": "at least eight net gains over the strongest archived reader and no net loss on abstention",
    }
    freeze(output / "protocol.json", archive)
    histories = study.archived_contexts(measure, tokenizer, latest, stored, {"counter": count, "digest": labels.digest})
    selections = {}
    for domain, (source_hash, _) in sorted(CORPORA.items()):
        cases = sorted(stored.keys() & tasks_for(domain).keys())
        path = Path("groupmem-source/data/final") / domain / f"synthetic_domain_channels_rolevariants_{domain}.json"
        original = EpisodeIndex(json.loads(verified(path, source_hash)), declared=True)
        resolver = ReviewSources(original)
        for case in cases:
            row = extra_answers[case]
            assert labels.digest(row["evidence"]) == row["evidence_sha256"]
            contexts = {**histories[case], "interpretation": row["evidence"]}
            candidates = []
            for policy in ORDER:
                answer = row["answer"] if policy == "interpretation" else stored[case][policy]["answer"]
                sources = resolver.packets(contexts[policy]) if policy in contexts else ()
                candidates.append(Candidate(policy, FAMILIES[policy], answer,
                                            frozenset(source["node"] for source in sources)))
            decisions = {mode: choose(candidates, "previous", mode=mode) for mode in MODES}
            selections[case] = {
                "choices": {mode: candidate.name for mode, (candidate, _) in decisions.items()},
                "votes": {mode: votes for mode, (_, votes) in decisions.items()},
                "source_count": {candidate.name: len(candidate.originals) for candidate in candidates},
            }
        print(f"Reconstructed sources and froze choices for {len(cases)} {domain} questions.", flush=True)
    assert selections.keys() == stored.keys()
    freeze(output / "choices.json", selections)

    # Historical judgments are consulted only after the complete policy output has been frozen.
    reports = defaultdict(list)
    for case in sorted(stored):
        candidates = {**stored[case], "interpretation": extra_answers[case]}
        grades = {name: bool(value["correct"]) for name, value in candidates.items()}
        baseline = candidates["previous"]
        flags = {mode: grades[name] if normalized_answer(candidates[name]["answer"]) != normalized_answer(baseline["answer"])
                 else grades["previous"] for mode, name in selections[case]["choices"].items()}
        alternate = {name for name, value in grades.items() if value and name != "previous"}
        entry = {"reference": grades["previous"], "repeat": grades["current"], **flags,
                 "candidate_union": bool(grades["previous"] or alternate),
                 "majority_eligible": any(score >= 2 for score in selections[case]["votes"]["source"].values())}
        for group in ("all", latest[case]["category"]):
            reports[group].append(entry)
    summary = {}
    for label, rows in reports.items():
        summary[label] = {"n": len(rows), **{field: sum(row[field] for row in rows) for field in rows[0]},
                          "vs_reference": {
                              mode: pair_metrics([(row["reference"], row[mode]) for row in rows]) for mode in MODES
                          }}
    assert summary["all"]["reference"] == 470 and summary["all"]["repeat"] == 469
    result = {"cases": len(selections), "groups": summary, "model_requests": 0,
              "choices_sha256": sha(output / "choices.json"), "protocol_sha256": sha(output / "protocol.json")}
    write(output / "audit.json", result)
    print(json.dumps(summary["all"], indent=2), flush=True)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--assets", type=Path, required=True)
    cli.add_argument("--output", type=Path, required=True)
    args = cli.parse_args()
    assets, output = args.assets.resolve(), args.output.resolve()
    sys.path.insert(0, str(assets / "groupmem-scoped-followup-20261208"))
    output.mkdir(parents=True, exist_ok=True)
    replay(assets, output)


if __name__ == "__main__":
    main()
