"""Train on archive replies, then compare fixed and learned evidence ranking."""

import argparse
from collections import Counter
from pathlib import Path
import sys
from time import perf_counter

import numpy as np

from examples.groupmem import CORPORA
from examples.groupmem_bge_segments import READ_SOURCES, READ_TOKENS, reader_packet, render_selection
from examples.groupmem_claim_review import ReviewSources
from examples.groupmem_evidence_routes_trial import base, domain_config, read, sha, write
from examples.groupmem_reader_coverage_trial import fast_tokenizer
from examples.groupmem_relation_ranker import FEATURES, FIXED, RelationRanker, fit, harvest
from examples.groupmem_subject_links_trial import CUTS, DEPTH, dense_bank
from quotemem_team.search import terms


ARMS = ("dense", "events", "fusion", "fixed", "learned")
EVENTS = "groupmem-event-index-20261210"


def fusion(*banks):
    votes = Counter()
    for bank in banks:
        for index, node in enumerate(bank, 1):
            votes[node] += 1 / (40 + index)
    return sorted(votes, key=lambda node: (-votes[node], node))


def train(args):
    samples = {}
    for domain in CORPORA:
        started = perf_counter()
        archive, _ = domain_config(args.dataset_dir, domain)
        samples[domain] = harvest(archive)
        assert samples[domain]
        print(domain, len(samples[domain]), "archive reply examples", round(perf_counter() - started, 1), flush=True)
    weights, validation = {}, {}
    for domain, cases in samples.items():
        training = np.concatenate([np.concatenate([p - n for _, _, _, p, n in group])
                                   for other, group in samples.items() if other != domain])
        coefficients = fit(training)
        weights[domain] = coefficients.tolist()
        result = validation[domain] = {"cases": len(cases), "training_pairs": len(training)}
        for label, profile in (("fixed", FIXED), ("learned", coefficients)):
            ranks = [1 + int(np.count_nonzero(n @ profile >= p @ profile)) for _, _, _, p, n in cases]
            result[label] = {"top1": sum(rank == 1 for rank in ranks),
                             "pairwise": sum(n.shape[0] + 1 - rank for (_, _, _, _, n), rank in zip(cases, ranks, strict=True)),
                             "pairs": sum(len(n) for _, _, _, _, n in cases)}
    data = {
        "features": FEATURES, "weights": weights, "reply_control": validation,
        "source_hashes": {domain: spec[0] for domain, spec in CORPORA.items()},
        "algorithm": sha(Path("examples/groupmem_relation_ranker.py")),
    }
    write(args.output / "calibration.json", data)
    return data


def prepare(args, rows, baseline):
    learned = train(args) if not (args.output / "calibration.json").exists() else read(args.output / "calibration.json")
    assert learned["algorithm"] == sha(Path("examples/groupmem_relation_ranker.py"))
    count = fast_tokenizer(args.assets)
    archived = args.assets / EVENTS
    events_proof = read(archived / "offline-audit.json")["manifests"]
    sealed = {}
    for domain in CORPORA:
        archive, questions = domain_config(args.dataset_dir, domain)
        relation = RelationRanker(archive)
        resolver = ReviewSources(archive)
        dense, dense_digest = dense_bank(args.assets, domain)
        path = archived / domain.lower() / "rankings.json"
        assert events_proof[domain]["baseline"] == sha(baseline) and events_proof[domain]["rankings"] == sha(path)
        events = read(path)
        coeff = np.asarray(learned["weights"][domain])
        result = {}
        for key, item in questions.items():
            row = rows[key]
            prefix = row["evidence"]
            question = item.query.partition(": ")[2]
            assert count(prefix) == row["reader_tokens"]
            seen = {entry["node"] for entry in resolver.packets(prefix)} | set(row["opened"])
            dense_rank = dense[key]["complete"][:100]
            event_rank = events[key]["event_keys"]["ranked"][:100]
            sparse = archive.transcript.scores(terms(question))
            lexical = [node for node in sorted(sparse, key=lambda node: (-sparse[node], node)) if node not in seen][:100]
            assert not seen.intersection(dense_rank) and not seen.intersection(event_rank)
            prior = fusion(dense_rank, event_rank, lexical)
            frame = result[key] = {"pool": prior}
            banks = {"dense": dense_rank, "events": event_rank, "fusion": prior}
            profile = relation.profile(question, item.asker)
            if prior:
                signals = np.vstack([relation.features(profile, node) for node in prior])
                for arm, policy in (("fixed", FIXED), ("learned", coeff)):
                    order = np.argsort(-(signals @ policy), kind="stable")
                    banks[arm] = fusion(prior, [prior[index] for index in order])
            else:
                banks.update(fixed=[], learned=[])
            for arm, bank in banks.items():
                context, selected, extra = reader_packet(prefix, bank[:DEPTH], archive, count)
                assert context[:len(prefix)] == prefix and extra <= READ_TOKENS
                frame[arm] = {"ranked": bank[:100], "packed": [r["node"] for r in selected], "tokens": extra}
        target = args.output / f"{domain.lower()}.json"
        write(target, result)
        sealed[domain] = {"rankings": sha(target), "dense": dense_digest, "events": sha(path)}
        print(domain, len(result), "questions sealed", flush=True)
    write(args.output / "seal.json", {"domains": sealed, "baseline": sha(baseline),
                                     "calibration": sha(args.output / "calibration.json")})


def audit(args, rows, baseline):
    from measure import contains, literal_evidence

    proof = read(args.output / "seal.json")
    assert proof["baseline"] == sha(baseline) and proof["calibration"] == sha(args.output / "calibration.json")
    reports, details = {}, {}
    for domain in CORPORA:
        archive, questions = domain_config(args.dataset_dir, domain)
        target = args.output / f"{domain.lower()}.json"
        assert proof["domains"][domain]["rankings"] == sha(target)
        ranks = read(target)
        assert ranks.keys() == questions.keys()
        tasks = {key: (domain, {"answer": case.answer, "question": case.query.partition(": ")[2]})
                 for key, case in questions.items()}
        reference = literal_evidence(archive, questions, tasks)
        for key, item in ranks.items():
            paths = reference[key]
            old = contains(rows[key]["evidence"], paths)
            groups = ["all", rows[key]["category"]]
            if paths and not old:
                groups.append("missing_phrase")
                if not rows[key]["correct"]:
                    groups.append("miss_with_missing_phrase")
            matched = set().union(*paths.values())
            counters = [reports.setdefault(group, Counter()) for group in groups]
            row = details[key] = {"groups": groups}
            for tally in counters:
                tally.update(cases=1, pool_phrase=not old and bool(matched.intersection(item["pool"])))
            for arm in ARMS:
                entry = item[arm]
                passages = [render_selection(archive, node)[1] for node in entry["packed"]]
                hit = not old and contains(passages, paths)
                row[arm] = hit
                for tally in counters:
                    tally[f"{arm}_visible"] += hit
                    tally[f"{arm}_tokens"] += entry["tokens"]
                    for cut in CUTS:
                        tally[f"{arm}_top{cut}"] += not old and bool(matched.intersection(entry["ranked"][:cut]))
            for arm in ("fixed", "learned"):
                for tally in counters:
                    tally[f"{arm}_only_vs_fusion"] += row[arm] and not row["fusion"]
                    tally[f"fusion_only_vs_{arm}"] += row["fusion"] and not row[arm]
        print(domain, len(ranks), "questions audited", flush=True)
    assert details.keys() == rows.keys()
    write(args.output / "offline-audit.json", {"groups": reports, "cases": details, "proof": proof, "api_calls": 0})


def pack_complement(args, rows, baseline):
    """Compare a spare-budget source and a reserved slot against the untouched event packet."""
    from measure import contains, literal_evidence

    proof = read(args.output / "seal.json")
    assert proof["baseline"] == sha(baseline)
    original = args.assets / EVENTS
    original_proofs = read(original / "offline-audit.json")["manifests"]
    count = fast_tokenizer(args.assets)
    sealed, profiles = {}, {}
    for domain in CORPORA:
        archive, questions = domain_config(args.dataset_dir, domain)
        learned_file = args.output / f"{domain.lower()}.json"
        primary_file = original / domain.lower() / "rankings.json"
        assert sha(learned_file) == proof["domains"][domain]["rankings"]
        assert sha(primary_file) == original_proofs[domain]["rankings"]
        learned, primary = read(learned_file), read(primary_file)
        profiles[domain] = {"primary": sha(primary_file), "learned": sha(learned_file)}
        for key in questions:
            prefix = rows[key]["evidence"]
            record = primary[key]["event_keys"]
            event_ids = [item["node"] for item in record["packed"]]
            event_context = [*prefix, *(render_selection(archive, node)[0] for node in event_ids)]
            assert len(set(event_ids)) == len(event_ids) and len(event_ids) <= READ_SOURCES
            before = count(event_context)
            used = record["extra"]
            assert before - count(prefix) == used
            remaining = READ_TOKENS - used
            offered = [node for node in learned[key]["learned"]["ranked"][:DEPTH] if node not in event_ids]
            supplement = None
            if len(event_ids) < READ_SOURCES:
                supplement = next((node for node in offered if count([
                    *event_context, render_selection(archive, node)[0]
                ]) - before <= remaining), None)
            frame = sealed[key] = {"events": event_ids,
                                  "spare": event_ids + ([supplement] if supplement else [])}
            if offered and len(event_ids) >= 2:
                order = list(dict.fromkeys([*event_ids[:3], offered[0], *record["ranked"][:DEPTH]]))
                _, selected, tokens = reader_packet(prefix, order, archive, count)
                assert tokens <= READ_TOKENS
                frame["reserve"] = [row["node"] for row in selected]
            else:
                frame["reserve"] = event_ids
        print(domain, len(questions), "complementary packs sealed", flush=True)
    path = args.output / "complementary-packets.json"
    write(path, sealed)

    reports = {}
    for domain in CORPORA:
        archive, questions = domain_config(args.dataset_dir, domain)
        tasks = {key: (domain, {"answer": item.answer, "question": item.query.partition(": ")[2]})
                 for key, item in questions.items()}
        reference = literal_evidence(archive, questions, tasks)
        for key in questions:
            baseline_visible = contains(rows[key]["evidence"], reference[key])
            labels = ["all"]
            if reference[key] and not baseline_visible and not rows[key]["correct"]:
                labels.append("miss_with_missing_phrase")
            for label in labels:
                report = reports.setdefault(label, Counter())
                report["cases"] += 1
                for arm, nodes in sealed[key].items():
                    visible = [render_selection(archive, node)[1] for node in nodes]
                    report[f"{arm}_new_phrase"] += not baseline_visible and contains(visible, reference[key])
                    report[f"{arm}_changed"] += nodes != sealed[key]["events"]
    write(args.output / "complementary-audit.json", {"groups": reports, "sealed": sha(path),
                                                     "inputs": profiles, "api_calls": 0})
    print({key: dict(g) for key, g in reports.items()}, flush=True)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("mode", choices=("train", "prepare", "audit", "complement"))
    for key in ("assets", "dataset-dir", "output"):
        cli.add_argument(f"--{key}", type=Path, required=True)
    args = cli.parse_args()
    args.output.mkdir(exist_ok=True, parents=True)
    if args.mode == "train":
        train(args)
        return
    rows, baseline = base(args.assets)
    if args.mode == "prepare":
        prepare(args, rows, baseline)
    else:
        sys.path.insert(0, str(args.assets / "groupmem-selection-fusion-20261208"))
        if args.mode == "complement":
            pack_complement(args, rows, baseline)
        else:
            audit(args, rows, baseline)


if __name__ == "__main__":
    main()
