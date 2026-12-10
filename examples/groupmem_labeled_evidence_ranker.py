"""Fit the relation ranker with independently annotated LoCoMo evidence turns."""

import argparse
from datetime import datetime, timedelta
import json
from pathlib import Path

import numpy as np

from examples.groupmem import CORPORA
from examples.groupmem_episode_index import EpisodeIndex
from examples.groupmem_evidence_routes_trial import read, sha, write
from examples.groupmem_relation_ranker import FEATURES, FIXED, RelationRanker, fit, focus_words


REVISION = "887091190789e8d6760e70b9edd696539923dc4f"
DATASET_SHA = {
    "conversations.jsonl": "abbe220013815b1761c07d9ab7d6147ee08fb089f1a8a083fd31188cdcd91444",
    "questions.jsonl": "4dd84cf65a28ece0ed6b2a1b7b2700ea639f4e7b2c5e1afcc511e47e81732790",
    "manifest.json": "1bebc6d3a66d493f9886a5498ced3d2727d4fca763476b7f9290037c89410e73",
}


def conversation(row):
    """Project text turns into the existing episode representation."""
    messages = []
    seen = set()
    for session in row["sessions"]:
        when = datetime.strptime(session["date_time"], "%I:%M %p on %d %B, %Y")
        for turn in session["messages"]:
            node = turn["dia_id"]
            if node in seen:
                raise ValueError("Duplicate dialogue turn in the source conversation")
            seen.add(node)
            text = turn["text"]
            if not text.strip():
                continue
            messages.append({"msg_node": node, "timestamp": (when + timedelta(seconds=turn["message_index"])).isoformat(),
                             "author": turn["speaker"], "role": turn["role"], "content": text,
                             "phase_name": f"Conversation session {session['session_index']}",
                             "topic": f"{row['speaker_a']} and {row['speaker_b']}"})
    return EpisodeIndex({row["sample_id"]: messages}, declared=True)


def labeled_cases(archive, questions):
    """Use evidence turn IDs as labels. Candidate features see question and source only."""
    relation = RelationRanker(archive)
    transcript = archive.transcript
    batches = []
    for question, expected in questions:
        if not expected or not expected <= transcript.by_node.keys():
            continue
        profile = relation.profile(question, "")
        if not profile[0]:
            continue
        positive_turns = sorted(expected)
        related = transcript.scores(focus_words(question))
        non_evidence = [node for node in sorted(related, key=lambda node: (-related[node], node))
                        if node not in expected][:30]
        positives, negatives = [], set()
        for node in positive_turns:
            features = relation.features(profile, node)
            positives.append(features)
            message = transcript.by_node[node]
            rivals = sorted(non_evidence, key=lambda other: (
                archive.membership[other] != archive.membership[node],
                transcript.by_node[other].author != message.author,
                -related[other], other,
            ))[:4]
            negatives.update(rivals)
        if negatives:
            batches.append((np.stack(positives), np.stack([relation.features(profile, key) for key in sorted(negatives)])))
    return batches


def pair_differences(cases):
    return np.concatenate([(positives[:, None, :] - negatives[None, :, :]).reshape(-1, len(FEATURES))
                           for positives, negatives in cases], axis=0)


def ranks(cases, policy):
    """Measure whether a known evidence turn beats every matched distractor."""
    flags = [float(np.max(positives @ policy)) > float(np.max(negatives @ policy))
             for positives, negatives in cases]
    return {"evidence_top1": sum(flags), "cases": len(flags)}


def calibrate(dataset, output):
    derived = {name: sha(dataset / name) for name in DATASET_SHA}
    if derived != DATASET_SHA:
        raise ValueError("Expected the pinned public LoCoMo-Refined dataset")
    manifest = read(dataset / "manifest.json")
    conversations = [json.loads(line) for line in (dataset / "conversations.jsonl").read_text().splitlines()]
    store = {row["sample_id"]: [] for row in conversations}
    total = 0
    for line in (dataset / "questions.jsonl").read_text().splitlines():
        item = json.loads(line)
        total += 1
        if not item["is_multi_modality"]:
            store[item["sample_id"]].append((item["question"], set(item["evidence"])))
    assert manifest["question_count"] == total and len(store) == len(conversations) == manifest["conversation_count"]
    corpora = {row["sample_id"]: labeled_cases(conversation(row), store[row["sample_id"]])
               for row in conversations}
    checks = {}
    for held_out, cases in corpora.items():
        training = [item for key, group in corpora.items() if key != held_out for item in group]
        trained = fit(pair_differences(training))
        checks[held_out] = {"fixed": ranks(cases, FIXED), "learned": ranks(cases, trained)}
    all_cases = [item for group in corpora.values() for item in group]
    pairs = pair_differences(all_cases)
    weights = fit(pairs).tolist()
    report = {"dataset_revision": REVISION, "dataset_hashes": derived,
              "training": "Text questions and explicit evidence turn identifiers only.",
              "paired_cases": len(all_cases), "paired_comparisons": len(pairs), "held_out_conversations": checks,
              "features": FEATURES, "weights": dict.fromkeys(CORPORA, weights),
              "source_hashes": {domain: spec[0] for domain, spec in CORPORA.items()},
              "algorithm": sha(Path("examples/groupmem_relation_ranker.py"))}
    write(output / "calibration.json", report)
    print(f"Fitted from {len(all_cases)} labeled text questions and {len(pairs)} turn comparisons.", flush=True)
    for label in ("fixed", "learned"):
        print(label, sum(item[label]["evidence_top1"] for item in checks.values()), "/", len(all_cases), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    args.output.mkdir(exist_ok=True, parents=True)
    calibrate(args.dataset, args.output)


if __name__ == "__main__":
    main()
