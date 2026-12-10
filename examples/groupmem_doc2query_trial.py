"""Evaluate predicted search keys against matched original-only Team retrieval."""

import argparse
from collections import Counter
from contextlib import closing
from itertools import zip_longest
from pathlib import Path
import sqlite3
import sys

import numpy as np

from examples.groupmem import CORPORA
from examples.groupmem_bge_segments import DIMENSIONS, READ_TOKENS, reader_packet
from examples.groupmem_bge_segments_trial import get_encoder
from examples.groupmem_bridges import SEARCH_NOISE
from examples.groupmem_claim_review import ReviewSources
from examples.groupmem_doc2query import load_expansions
from examples.groupmem_evidence_routes_trial import base, domain_config, read, sha, write
from examples.groupmem_qwen_dense_trial import bge_vectors
from examples.groupmem_reader_coverage_trial import fast_tokenizer
from examples.groupmem_relation_ranker import final_question, harvest
from examples.groupmem_revision_documents_trial import event_bank
from examples.groupmem_subject_links_trial import dense_bank
from quotemem_team.search import terms


LEXICAL_ARMS = ("original", "expanded", "repeated_terms", "new_terms")
ARMS = (*LEXICAL_ARMS, "original_dense", "generated_dense", "contextual_dense", "event",
        "event_and_original", "event_and_expanded", "event_and_dense", "event_and_contextual")
TOP = 240
SHORTLIST = 26
CUTS = (10, SHORTLIST, 100, TOP)


def merge(first, second):
    return list(dict.fromkeys(node for pair in zip_longest(first, second) for node in pair if node is not None))[:TOP]


class ExpansionIndex:
    """Keep generated fields separately weighted. Results contain original IDs only."""

    def __init__(self, database, archive, nodes, expansions):
        self.db = database
        self.nodes = nodes
        views = {name: [] for name in LEXICAL_ARMS}
        for index, node in enumerate(nodes, 1):
            message = archive.transcript.by_node[node]
            episode = archive.episodes[archive.membership[node]]
            labels = " ".join((message.channel, message.role, episode.phase, episode.topic))
            source_terms, predicted = terms(message.text) | terms(labels), terms(expansions[node])
            record = index, message.text, labels
            views["original"].append((*record, ""))
            views["expanded"].append((*record, expansions[node]))
            views["repeated_terms"].append((*record, " ".join(sorted(predicted & source_terms))))
            views["new_terms"].append((*record, " ".join(sorted(predicted - source_terms))))
        for name, documents in views.items():
            self.db.execute(f"CREATE VIRTUAL TABLE {name} USING fts5(body, labels, predicted, tokenize='porter unicode61')")
            self.db.executemany(f"INSERT INTO {name}(rowid,body,labels,predicted) VALUES (?,?,?,?)", documents)
        self.db.commit()

    def search(self, question, seen):
        vocabulary = sorted(terms(question) - SEARCH_NOISE)
        query = " OR ".join('"' + word.replace('"', '""') + '"' for word in vocabulary)
        if not query:
            return {view: [] for view in LEXICAL_ARMS}
        output = {}
        for view in LEXICAL_ARMS:
            rows = self.db.execute(f"SELECT rowid FROM {view} WHERE {view} MATCH ? "
                                   f"ORDER BY bm25({view}, 1, 0.25, 0.65), rowid LIMIT ?",
                                   (query, TOP + len(seen)))
            output[view] = [self.nodes[rowid - 1] for (rowid,) in rows if self.nodes[rowid - 1] not in seen][:TOP]
        return output



def reply_probe(archive, lexical):
    """Test real conversation linkage using no benchmark questions or references."""
    counted = {view: Counter() for view in LEXICAL_ARMS}
    cases = []
    for parent, reply, _, _, _ in harvest(archive, limit=384):
        question = final_question(archive.transcript.by_node[parent].text)
        assert question is not None
        result = lexical.search(question, {parent})
        positions = {}
        for name, entries in result.items():
            position = next((rank for rank, node in enumerate(entries, 1) if node == reply), None)
            for cut in CUTS:
                counted[name][f"top{cut}"] += position is not None and position <= cut
            positions[name] = position
        cases.append({"parent": parent, "reply": reply, "rank": positions})
    return {"summary": counted, "cases": cases}


def semantic_keys(encoder, expansions, nodes):
    active = [node for node in nodes if expansions[node]]
    if not active:
        return active, np.empty((0, DIMENSIONS), dtype=np.float32)
    unique = sorted({expansions[node] for node in active})
    positions = {text: index for index, text in enumerate(unique)}
    vectors = np.concatenate([encoder.encode(unique[start:start + 512])
                              for start in range(0, len(unique), 512)])
    return active, vectors[[positions[expansions[node]] for node in active]]


def contextual_keys(archive, expansions, nodes):
    """Bind a generic predicted query to the original discussion in search."""
    indexed = {}
    for node in nodes:
        item = archive.transcript.by_node[node]
        scope = archive.episodes[archive.membership[node]]
        labels = ". ".join(dict.fromkeys(
            label for label in (item.channel, scope.phase, scope.topic, item.role) if label
        ))
        indexed[node] = f"{expansions[node]}. {labels}"
    return indexed


def ordered_dense(scores, active, seen):
    order = np.argsort(-scores, kind="stable")
    return [active[idx] for idx in order if active[idx] not in seen][:TOP]


def rank(args):
    rows, baseline = base(args.assets)
    encoder, _, model = get_encoder(args.assets)
    meter = fast_tokenizer(args.assets)
    proof = {}
    for domain in args.domains:
        root = args.output / domain.lower()
        archive, questions = domain_config(args.dataset_dir, domain)
        messages = archive.transcript.by_node
        nodes, cases = sorted(messages), sorted(questions)
        expansions, _ = load_expansions(root, domain, nodes)
        active, embeddings = semantic_keys(encoder, expansions, nodes)
        label_keys = contextual_keys(archive, expansions, active)
        context_ids, context_vectors = semantic_keys(encoder, label_keys, active)
        assert context_ids == active
        _, _, vectors = bge_vectors(args.assets, domain, nodes, cases, questions)
        similarities = vectors @ embeddings.T
        context_scores = vectors @ context_vectors.T
        events, event_pin = event_bank(args.assets, domain, baseline)
        originals, original_pin = dense_bank(args.assets, domain)
        resolver = ReviewSources(archive)
        results = {}
        with closing(sqlite3.connect(":memory:")) as db:
            lexical = ExpansionIndex(db, archive, nodes, expansions)
            write(root / "reply-probe.json", reply_probe(archive, lexical))
            for offset, key in enumerate(cases):
                prefix = rows[key]["evidence"]
                seen = {packet["node"] for packet in resolver.packets(prefix)}
                question = questions[key].query.partition(": ")[2]
                raw = lexical.search(question, seen)
                dense = ordered_dense(similarities[offset], active, seen)
                contextual = ordered_dense(context_scores[offset], active, seen)
                event = events[key]["event_keys"]["ranked"]
                banks = {**raw, "original_dense": originals[key]["complete"], "generated_dense": dense,
                         "contextual_dense": contextual, "event": event,
                         "event_and_original": merge(event, raw["original"]),
                         "event_and_expanded": merge(event, raw["expanded"]), "event_and_dense": merge(event, dense),
                         "event_and_contextual": merge(event, contextual)}
                record = results[key] = {}
                assert meter(prefix) == rows[key]["reader_tokens"]
                for name, ranking in banks.items():
                    assert len(ranking) == len(set(ranking)) and not seen.intersection(ranking)
                    context, packed, tokens = reader_packet(prefix, ranking[:SHORTLIST], archive, meter)
                    assert context[:len(prefix)] == prefix and tokens <= READ_TOKENS
                    record[name] = {"ranked": ranking, "packed": [entry["node"] for entry in packed], "extra": tokens}
        path = root / "ranks.json"
        write(path, results)
        expanded_terms = sum(bool(terms(expansions[node]) - messages[node].words - SEARCH_NOISE)
                             for node in active)
        proof[domain] = {"ranks": sha(path), "expansions": sha(root / "seal.json"), "events": event_pin,
                         "reply_probe": sha(root / "reply-probe.json"),
                         "original_dense": original_pin, "generated_nonempty": len(active),
                         "unique_generated": len(set(expansions[node] for node in active)),
                         "keys_new_body_terms": expanded_terms}
        print(domain, len(results), "questions ranked against", len(active), "nonempty keys", flush=True)
    write(args.output / "ranks-seal.json", {"baseline": sha(baseline), "model": model["model_hash"], "domains": proof})


def audit(args):
    from measure import contains, literal_evidence

    rows, baseline = base(args.assets)
    seal_path = args.output / "ranks-seal.json"
    seal = read(seal_path)
    assert seal["baseline"] == sha(baseline)
    groups, details = {}, {}
    for domain in seal["domains"]:
        archive, cases = domain_config(args.dataset_dir, domain)
        root = args.output / domain.lower()
        proof = seal["domains"][domain]
        assert proof["ranks"] == sha(root / "ranks.json") and proof["expansions"] == sha(root / "seal.json")
        ranks = read(root / "ranks.json")
        assert ranks.keys() == cases.keys()
        tasks = {key: (domain, {"question": item.query.partition(": ")[2], "answer": item.answer})
                 for key, item in cases.items()}
        refs = literal_evidence(archive, cases, tasks)
        for key, records in ranks.items():
            targets = set().union(*refs[key].values())
            missing = bool(targets) and not contains(rows[key]["evidence"], refs[key])
            labels = ["all", f"{domain}/{cases[key].category}"]
            if missing and not rows[key]["correct"]:
                labels += ["prior_error_source_gap", f"{domain}/prior_error_source_gap"]
            details[key] = frame = {"missing": missing}
            for name in ARMS:
                entry = records[name]
                packed = sorted(targets.intersection(entry["packed"])) if missing else []
                frame[name] = packed
                for label in labels:
                    counter = groups.setdefault(label, {}).setdefault(name, Counter())
                    counter.update(cases=1, packed=bool(packed))
                    for cut in CUTS:
                        counter[f"top{cut}"] += missing and bool(targets.intersection(entry["ranked"][:cut]))
    write(args.output / "audit.json", {"cases": details, "groups": groups, "ranks": sha(seal_path), "api_calls": 0})
    for group, stats in groups.items():
        if group in {"all", "prior_error_source_gap"}:
            print(group, {arm: (s["cases"], s["top240"], s["top26"], s["packed"]) for arm, s in stats.items()}, flush=True)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("stage", choices=("rank", "audit"))
    cli.add_argument("--dataset-dir", type=Path, required=True)
    cli.add_argument("--assets", type=Path, required=True)
    cli.add_argument("--output", type=Path, required=True)
    cli.add_argument("--domains", nargs="+", choices=CORPORA, default=["Technology"])
    args = cli.parse_args()
    if args.stage == "rank":
        rank(args)
    else:
        sys.path.insert(0, str(args.assets / "groupmem-selection-fusion-20261208"))
        audit(args)


if __name__ == "__main__":
    main()
