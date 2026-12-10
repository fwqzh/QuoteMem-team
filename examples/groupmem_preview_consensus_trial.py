"""Learn stable original-source selection from independent preview decisions."""

import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path
import sys

import numpy as np

from examples.groupmem import CORPORA
from examples.groupmem_answer_provenance import load_run, pinned_prompts
from examples.groupmem_archive_agent import decode
from examples.groupmem_context_repeat_trial import EARLIER, LATER, RESERVED
from examples.groupmem_evidence_inquiry import reader_context
from examples.groupmem_evidence_routes_trial import domain_config, read, sha, write
from examples.groupmem_qwen_dense_trial import bge_vectors
from examples.groupmem_reader_coverage_trial import fast_tokenizer
from examples.groupmem_relation_ranker import FEATURES, FIXED, RelationRanker, fit
from examples.groupmem_source_spans import SourceSpan
from quotemem_team.search import terms


PREVIEWS = "groupmem-main-52e2c3d-full-20261208/previews.jsonl"
STARTING = "groupmem-main-35edb6f-full-20261205/contexts.json"
LIMIT = 12
ARMS = ("preview", "fixed", "consensus", "earlier", "later")
STUDENT_FEATURES = (*FEATURES, "dense_relative", "preview_prior", "preview_term_mass")


def selected_ids(row, offered):
    value = decode(row["selection"])
    if value is None or not isinstance(value.get("open"), list):
        return set()
    return {item["id"] for item in value["open"][:12]
            if isinstance(item, dict) and isinstance(item.get("id"), str) and item["id"] in offered}


def differences(frame, control, *, balanced=False):
    """Use consensus positives and high-ranking candidates neither teacher requested."""
    known = frame["consensus"]
    selection = [i for i in np.argsort(-control, kind="stable") if i not in frame["requested"]]
    if balanced and len(selection) > 8:
        remainder = len(selection) - 4
        representative = [selection[4 + i] for i in np.linspace(0, remainder - 1, 4, dtype=int)]
        negative = [*selection[:4], *representative]
    else:
        negative = selection[:8]
    if not negative or not known:
        return None
    signals = frame["signals"]
    return np.vstack([signals[p] - signals[negative] for p in sorted(known)])


def packed(archive, prefix, nodes, count, budget):
    additions = []
    for node in nodes:
        message = archive.transcript.by_node[node]
        scope = archive.episodes[archive.membership[node]].phase
        text = message.render()
        additions.append(f"{text}\nConversation phase: {scope}" if scope else text)
    result = reader_context(prefix, additions, count, budget)
    assert result[:3] == prefix[:3] and count(result) <= budget
    return result


def material(args, domain, archive, cases, decks, ancient, recent):
    source = archive.transcript.by_node
    nodes, keys = sorted(source), sorted(cases)
    position = {node: i for i, node in enumerate(nodes)}
    heads, _, queries = bge_vectors(args.assets, domain, nodes, keys, cases)
    score = queries @ heads.T
    relation = RelationRanker(archive)
    inputs = {}
    for offset, key in enumerate(keys):
        case = cases[key]
        question = case.query.partition(": ")[2]
        profile = relation.profile(question, case.asker)
        offered = [item["id"] for item in decks[key]["ids"]]
        assert len(offered) == len(set(offered))
        offered_set = set(offered)
        earlier, later = (selected_ids(answer[key], offered_set) for answer in (ancient, recent))
        dense = np.asarray([score[offset, position[node]] for node in offered])
        relative = np.empty(len(offered))
        for rank, i in enumerate(np.argsort(-dense, kind="stable")):
            relative[i] = 1 - rank / max(1, len(offered) - 1)
        signals = []
        weights = profile[0]
        for i, entry in enumerate(decks[key]["ids"]):
            msg = source[entry["id"]]
            assert 0 <= entry["start"] < entry["end"] <= len(msg.text)
            preview = SourceSpan(msg, entry["start"], entry["end"])
            overlap = sum(weights[term] for term in sorted(terms(preview.quote) & weights.keys()))
            signals.append(np.r_[relation.features(profile, msg.node), relative[i], 10 / (10 + i), overlap])
        inputs[key] = {
            "nodes": offered,
            "signals": np.vstack(signals),
            "consensus": {i for i, node in enumerate(offered) if node in earlier & later},
            "requested": {i for i, node in enumerate(offered) if node in earlier | later},
        }
    return inputs


def prepare(args):
    prompts, _ = pinned_prompts(args.dataset_dir)
    original, repeated = (load_run(args.assets / name, prompts) for name in (EARLIER, LATER))
    old, new = original.rows, repeated.rows
    manifest = read(args.assets / LATER / "protocol.json")
    pins = manifest["file_hashes"]
    previews, start = args.assets / PREVIEWS, args.assets / STARTING
    for path in (previews, start):
        assert sha(path) in [value for name, value in pins.items() if name.endswith(path.name)]
    decks = {row["case"]: row for row in map(json.loads, previews.open())}
    starting = read(start)
    assert decks.keys() == starting.keys() == old.keys() == new.keys()
    count = fast_tokenizer(args.assets)
    reserved = args.assets / RESERVED
    previous_pilot = args.assets / LATER / "selected-policy.json"
    excluded = set(read(reserved)["cases"]) | set(read(previous_pilot)["pilot_cases"])
    features, training = {}, {}
    control = np.r_[FIXED, 0.55, 0.22, 0.12]
    for domain in CORPORA:
        archive, cases = domain_config(args.dataset_dir, domain)
        features[domain] = material(args, domain, archive, cases, decks, old, new)
        samples = [diff for key, frame in features[domain].items() if key not in excluded and
                   (diff := differences(frame, frame["signals"] @ control, balanced=args.balanced_negatives)) is not None]
        assert samples
        training[domain] = np.vstack(samples)
        print(domain, len(features[domain]), "preview decks and", len(training[domain]), "training comparisons",
              flush=True)

    reports, coeff = {}, {}
    for domain in CORPORA:
        archive, cases = domain_config(args.dataset_dir, domain)
        train_domains = [other for other in CORPORA if other != domain]
        training_data = np.concatenate([training[other] for other in train_domains])
        weight = fit(training_data)
        coeff[domain] = {"trained_on": train_domains, "weights": weight.tolist(), "pairs": len(training_data)}
        for key, frame in features[domain].items():
            candidates, signals = frame["nodes"], frame["signals"]
            prefix = starting[key]["passages"]
            budget = starting[key]["tokens"]
            assert count(prefix) == budget
            prior = signals @ control
            learned = signals @ weight
            order = {
                "preview": candidates[:LIMIT],
                "fixed": [candidates[i] for i in np.argsort(-prior, kind="stable")[:LIMIT]],
                "consensus": [candidates[i] for i in np.argsort(-learned, kind="stable")[:LIMIT]],
                "earlier": old[key]["opened"],
                "later": new[key]["opened"],
            }
            if args.balanced_negatives:
                combined = prior / max(prior.std(), 1e-8) + 0.35 * learned / max(learned.std(), 1e-8)
                order["guided"] = [candidates[i] for i in np.argsort(-combined, kind="stable")[:LIMIT]]
            labels = {candidates[i] for i in frame["consensus"]}
            reports[key] = {
                arm: {"nodes": picked, "evidence": packed(archive, prefix, picked, count, budget),
                      "agreed_recalled": len(labels.intersection(picked)), "agreed_count": len(labels)}
                for arm, picked in order.items()
            }
        print(domain, len(cases), "held-out preview contexts sealed", flush=True)
    assert reports.keys() == old.keys()
    path = args.output / "packets.json"
    write(path, reports)
    seal = {"old": original.proof, "new": repeated.proof, "previews": sha(previews),
            "starting": sha(start), "packets": sha(path), "features": STUDENT_FEATURES,
            "fixed": control.tolist(), "folds": coeff, "excluded": [sha(reserved), sha(previous_pilot)], "api_calls": 0}
    if args.balanced_negatives:
        seal["balanced_negatives"] = True
    write(args.output / "seal.json", seal)


def audit(args):
    from measure import contains, literal_evidence

    root = args.output
    seal = read(root / "seal.json")
    path = root / "packets.json"
    assert seal["packets"] == sha(path)
    assert sha(args.assets / PREVIEWS) == seal["previews"] and sha(args.assets / STARTING) == seal["starting"]
    prefix = read(args.assets / STARTING)
    frames = read(path)
    groups, details = defaultdict(lambda: defaultdict(Counter)), {}
    for domain in CORPORA:
        archive, cases = domain_config(args.dataset_dir, domain)
        tasks = {key: (domain, {"answer": case.answer, "question": case.query.partition(": ")[2]})
                 for key, case in cases.items()}
        references = literal_evidence(archive, cases, tasks)
        for key, case in cases.items():
            reference = references[key]
            initial = contains(prefix[key]["passages"], reference)
            record = details[key] = {}
            arms = (*ARMS, "guided") if seal.get("balanced_negatives") else ARMS
            for arm in arms:
                packet = frames[key][arm]
                hit = contains(packet["evidence"], reference)
                record[arm] = hit
                for bucket in ("all", case.category, domain.lower()):
                    groups[bucket][arm].update(cases=1, searchable=bool(reference), visible=hit, gained=hit and not initial,
                                              lost=initial and not hit, agreed_count=packet["agreed_count"],
                                              agreed_recalled=packet["agreed_recalled"])
    assert len(details) == len(frames) == 715
    write(root / "audit.json", {"groups": groups, "cases": details, "rankings": sha(path), "api_calls": 0})
    print(dict(groups["all"]), flush=True)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("mode", choices=("prepare", "audit"))
    for name in ("assets", "dataset-dir", "output"):
        cli.add_argument(f"--{name}", type=Path, required=True)
    cli.add_argument("--balanced-negatives", action="store_true")
    args = cli.parse_args()
    args.output.mkdir(exist_ok=True, parents=True)
    if args.mode == "prepare":
        prepare(args)
    else:
        sys.path.insert(0, str(args.assets.resolve() / "groupmem-selection-fusion-20261208"))
        audit(args)


if __name__ == "__main__":
    main()
