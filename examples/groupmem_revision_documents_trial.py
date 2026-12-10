"""Compare whole-message replacement evidence with existing retrieval lanes."""

import argparse
from collections import Counter
import json
from pathlib import Path
import sys

from examples.groupmem import CORPORA, verified
from examples.groupmem_bge_segments import READ_TOKENS, reader_packet
from examples.groupmem_bge_segments_trial import get_encoder
from examples.groupmem_claim_review import ReviewSources
from examples.groupmem_evidence_routes_trial import base, domain_config, read, sha, write
from examples.groupmem_reader_coverage_trial import fast_tokenizer
from examples.groupmem_revision_documents import replacement_document
from examples.groupmem_subject_links_trial import DEPTH, dense_bank
from examples.groupmem_updates import update_query
from quotemem_team.search import terms


EVENT_BANK = "groupmem-event-index-20261210"
CUTS = (10, 26, 100)
SEARCH_ARMS = ("revision_background", "revision_replacement", "revision_joint")
CONTROLS = ("dense", "event", "same_sources_lexical")
ARMS = (*CONTROLS, *SEARCH_ARMS, "event_plus_revision")


def complement(question, event_rank, revision_rank):
    """Reserve one source for current-plan questions and keep all other cases identical."""
    if not update_query(question) or not revision_rank:
        return event_rank
    candidate = revision_rank[0]
    if candidate in event_rank[:2]:
        return event_rank
    return [*event_rank[:2], candidate, *(node for node in event_rank[2:] if node != candidate)]


def event_bank(assets, domain, baseline):
    root = assets / EVENT_BANK / domain.lower()
    path = root / "rankings.json"
    proof = read(root / "rankings-proof.json")
    if proof["rankings"] != sha(path) or proof["baseline"] != sha(baseline):
        raise ValueError(f"Event rankings for {domain} failed verification")
    return read(path), proof["rankings"]


def prepare(args):
    rows, baseline = base(args.assets)
    measure = fast_tokenizer(args.assets)
    encoder, _, model = get_encoder(args.assets)
    outputs, provenance = {}, {}
    for domain in CORPORA:
        archive, questions = domain_config(args.dataset_dir, domain)
        nodes = archive.transcript.by_node
        resolver = ReviewSources(archive)
        dense, dense_sha = dense_bank(args.assets, domain)
        events, event_sha = event_bank(args.assets, domain, baseline)
        documents = {
            node: document for node, message in sorted(nodes.items())
            if (document := replacement_document(message, discourse=args.discourse)) is not None
        }
        texts = []
        for node, entry in documents.items():
            scope = archive.episodes[archive.membership[node]]
            texts.extend(entry.keys(scope))
        names = list(documents)
        vectors = encoder.encode(texts)
        questions_text = {key: case.query.partition(": ")[2] for key, case in sorted(questions.items())}
        search = encoder.encode([
            "Represent this sentence for searching relevant passages: " + q for q in questions_text.values()
        ])
        scores = (search @ vectors.T).reshape(len(questions), len(names), len(SEARCH_ARMS))
        for ordinal, (key, question) in enumerate(questions_text.items()):
            prefix = rows[key]["evidence"]
            seen = {packet["node"] for packet in resolver.packets(prefix)} | set(rows[key]["opened"])
            assert measure(prefix) == rows[key]["reader_tokens"]
            relevance = archive.transcript.scores(terms(question))
            eligible = [position for position, node in enumerate(names) if node not in seen]
            lexical = sorted(eligible, key=lambda at: (-relevance.get(names[at], 0), names[at]))
            ordering = {"same_sources_lexical": lexical}
            for side, label in enumerate(SEARCH_ARMS):
                signal = scores[ordinal, :, side]
                ordering[label] = sorted(eligible, key=lambda at: (-signal[at], names[at]))
            rankings = {
                "dense": dense[key]["complete"],
                "event": events[key]["event_keys"]["ranked"],
                **{label: [names[at] for at in rank[:max(CUTS)]] for label, rank in ordering.items()},
            }
            rankings["event_plus_revision"] = complement(question, rankings["event"], rankings["revision_joint"])
            outputs[key] = {}
            for label, ranking in rankings.items():
                assert len(ranking) == len(set(ranking)) and not seen.intersection(ranking)
                context, packed, extra = reader_packet(prefix, ranking[:DEPTH], archive, measure)
                assert context[:len(prefix)] == prefix and extra <= READ_TOKENS
                outputs[key][label] = {"ranked": ranking[:max(CUTS)], "packed": [item["node"] for item in packed],
                                       "extra": extra}
        provenance[domain] = {
            "source": CORPORA[domain][0], "dense": dense_sha, "event": event_sha,
            "documents": {node: [item.background.start, item.background.end,
                                 item.replacement.start, item.replacement.end] for node, item in documents.items()},
        }
        print(domain, len(documents), "replacement documents ranked on", len(questions), "questions", flush=True)
    assert outputs.keys() == rows.keys()
    name = args.output / "packets.json"
    write(name, outputs)
    write(args.output / "seal.json", {
        "packets": sha(name), "baseline": sha(baseline), "model": model["model_hash"],
        "tokenizer": model["tokenizer_hash"], "domains": provenance, "discourse": args.discourse,
    })


def change_labels(dataset, domain):
    """Load generation labels only for post-seal provenance checks."""
    root = dataset / "data" / "final" / domain
    source = json.loads(verified(root / f"synthetic_domain_channels_rolevariants_{domain}.json", CORPORA[domain][0]))
    return {row["msg_node"]: row["decision_change_metadata"]
            for channel in source.values() for row in channel if row.get("decision_change_metadata")}


def audit(args):
    from measure import contains, literal_evidence

    rows, baseline = base(args.assets)
    name = args.output / "packets.json"
    seal = read(args.output / "seal.json")
    if seal["packets"] != sha(name) or seal["baseline"] != sha(baseline):
        raise ValueError("Ranking seal does not match current inputs")
    packets = read(name)
    assert packets.keys() == rows.keys()
    result, groups, inventory = {}, {}, {}
    changed = Counter()
    for domain in CORPORA:
        archive, cases = domain_config(args.dataset_dir, domain)
        labels = change_labels(args.dataset_dir, domain)
        detected = seal["domains"][domain]["documents"]
        inventory[domain] = {"detected": len(detected), "tagged_change": len(labels),
                             "detected_tagged": len(set(labels) & detected.keys())}
        tasks = {key: (domain, {"answer": case.answer, "question": case.query.partition(": ")[2]})
                 for key, case in cases.items()}
        refs = literal_evidence(archive, cases, tasks)
        for key, case in cases.items():
            ordinary = packets[key]["event"]
            combined = packets[key]["event_plus_revision"]
            if ordinary["packed"] != combined["packed"]:
                changed["all"] += 1
                changed["previous_errors" if not rows[key]["correct"] else "previous_correct"] += 1
                changed[case.category] += 1
            ref = refs[key]
            matching = set().union(*ref.values())
            before = contains(rows[key]["evidence"], ref)
            if not matching or before or rows[key]["correct"]:
                continue
            result[key] = {}
            for group in ("all", case.category):
                stats = groups.setdefault(group, {name: Counter() for name in ARMS})
                for arm in ARMS:
                    item = packets[key][arm]
                    stats[arm]["eligible"] += 1
                    for cut in CUTS:
                        found = set(item["ranked"][:cut]) & matching
                        stats[arm][f"top{cut}"] += bool(found)
                    visible = [node for node in item["packed"] if node in matching]
                    stats[arm]["packed"] += bool(visible)
                    result[key][arm] = visible
    write(args.output / "audit.json", {"inventory": inventory, "groups": groups, "cases": result,
                                      "changed_contexts": changed,
                                      "retrieval_sha256": sha(name), "api_calls": 0})
    print(inventory, groups, flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=("prepare", "audit"))
    parser.add_argument("--discourse", action="store_true", help="Include inline contrasts as well as headings")
    parser.add_argument("--dataset-dir", type=Path, required=True)
    parser.add_argument("--assets", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    if args.stage == "prepare":
        prepare(args)
    else:
        sys.path.insert(0, str(args.assets / "groupmem-selection-fusion-20261208"))
        audit(args)


if __name__ == "__main__":
    main()
