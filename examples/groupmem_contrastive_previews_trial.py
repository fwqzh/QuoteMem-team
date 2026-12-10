"""Expand original-source previews with contrastive feedback across discussions."""

import argparse
from collections import Counter, defaultdict
from functools import lru_cache
from itertools import zip_longest
import json
from pathlib import Path
import sys
from zipfile import ZipFile

import numpy as np
from tokenizers import Tokenizer

from examples.groupmem import CORPORA
from examples.groupmem_bridges import SEARCH_NOISE
from examples.groupmem_evidence_routes_trial import domain_config, read, sha, write
from examples.groupmem_preview_consensus_trial import PREVIEWS
from examples.groupmem_revision_documents_trial import EVENT_BANK
from examples.groupmem_revision_probe import rank_nodes, segment_max, source_vectors
from examples.groupmem_source_previews import Preview
from examples.groupmem_source_spans import SourceSpan, spans
from quotemem_team.search import terms


KEEP = 64
LIMIT = 110
FEEDBACK = 36
MAX_TERMS = 8
DEPTH = 240
ARMS = ("hybrid", "shared_feedback", "contrastive_feedback")
TOKENIZER = "groupmem-main-52e2c3d-full-20261208/tokenizer.zip"
MISS_AUDIT = "groupmem-preview-consensus-20261210/missed-twice-evidence.json"
RESCUE_AUDIT = "groupmem-missing-update-probe-20261210/rescue-source-audit.json"


def interleave(*lists):
    return list(dict.fromkeys(node for row in zip_longest(*lists) for node in row if node is not None))


def language_model(seeds, query, index):
    """Rank-weighted term frequencies and author support in a set of early previews."""
    mass = Counter()
    authors = defaultdict(set)
    for rank, message in seeds:
        useful = {word for word in message.words - query - SEARCH_NOISE
                  if len(word) >= 4 and 3 <= len(index.postings[word]) <= len(index.by_node) // 12}
        if not useful:
            continue
        weight = 1 / ((5 + rank) * len(useful))
        for word in sorted(useful):
            mass[word] += weight
            authors[word].add(message.author)
    normalizer = sum(mass.values()) or 1
    return {word: amount / normalizer for word, amount in mass.items()}, authors


def expansion(positive, negative, query, index):
    mass, authors = language_model(positive, query, index)
    outside, _ = language_model(negative, query, index)
    weighted = {
        word: w * index.term_weights[word] * ((w + 0.003) / (w + outside.get(word, 0) + 0.003))
        for word, w in mass.items() if len(authors[word]) >= 2
    }
    main = sorted(weighted, key=lambda word: (-weighted[word], word))[:MAX_TERMS]
    scale = sum(weighted[word] for word in main) or 1
    return {word: weighted[word] / scale for word in main}


def feedback_rank(index, direct, query, visible, weights):
    if not weights:
        return []
    extra, hits = Counter(), Counter()
    for word, weight in weights.items():
        for node in index.postings[word]:
            if node in visible:
                continue
            extra[node] += weight * index.length_weights[node]
            hits[node] += 1
    total = sum(index.term_weights[word] for word in query if word in index.term_weights) or 1
    candidates = [node for node in extra if hits[node] >= 2 or direct.get(node, 0)]
    return sorted(candidates, key=lambda node: (-(0.65 * direct.get(node, 0) / total + 0.35 * extra[node]), node))[:DEPTH]


def branches(archive, previews, query):
    index = archive.transcript
    seeds = [(rank, index.by_node[node]) for rank, node in enumerate(previews[:FEEDBACK], 1)]
    shared = expansion(seeds, (), query, index)
    scoped = defaultdict(list)
    for seed in seeds:
        message = seed[1]
        if message.words & query:
            episode = archive.episodes[archive.membership[message.node]]
            scoped[(episode.channel, episode.topic or episode.phase)].append(seed)
    eligible = [rows for rows in scoped.values() if len({message.author for _, message in rows}) >= 2]
    ordered = sorted(eligible, key=lambda rows: -sum(1 / (5 + rank) for rank, _ in rows))[:3]
    views = [expansion(rows, [seed for seed in seeds if seed not in rows], query, index) for rows in ordered]
    return shared, [view for view in views if view]


def preview_meter(assets):
    with ZipFile(assets / TOKENIZER) as archive:
        tokenizer = Tokenizer.from_str(archive.read("deepseek_v4_tokenizer/tokenizer.json").decode())

    @lru_cache(maxsize=10_000)
    def count(text):
        return len(tokenizer.encode(text, add_special_tokens=False).ids)

    return count


def original_preview(archive, entry):
    message = archive.transcript.by_node[entry["id"]]
    assert 0 <= entry["start"] < entry["end"] <= len(message.text)
    scope = archive.episodes[archive.membership[message.node]]
    return Preview(SourceSpan(message, entry["start"], entry["end"]), scope.phase)


def pack(archive, frozen, novel, query, weights, count, ceiling, *, spans_by_node=None):
    """Keep the leading previews exact and interleave discoveries into the remaining budget."""
    output = frozen[:KEEP]
    protected = len(output)
    prefix = [preview.render() for preview in output]
    used = count("\n".join(prefix))
    assert used <= ceiling
    existing = {preview.node for preview in frozen}
    index = archive.transcript
    merged = dict.fromkeys(interleave(novel, (preview.node for preview in frozen[KEEP:])))
    old = {preview.node: preview for preview in frozen[KEEP:]}
    for node in merged:
        if len(output) >= LIMIT:
            break
        preview = old.get(node)
        if preview is None:
            assert node not in existing
            message = index.by_node[node]
            candidates = spans(message)
            if not candidates:
                continue

            def relevance(part):
                words = terms(part.quote)
                direct = sum(index.term_weights.get(word, 0) for word in sorted(words & query))
                expansion_mass = sum(weights.get(word, 0) for word in sorted(words & weights.keys()))
                return direct + 4 * expansion_mass, -part.start

            quote = (spans_by_node or {}).get(node) or max(candidates, key=relevance)
            assert quote.message is message and 0 <= quote.start < quote.end <= len(message.text)
            scope = archive.episodes[archive.membership[node]]
            preview = Preview(quote, scope.phase)
        rendered = preview.render()
        estimate = used + count("\n" + rendered)
        if estimate <= ceiling:
            output.append(preview)
            prefix.append(rendered)
            used = estimate
    while count("\n".join(prefix)) > ceiling:
        assert len(output) > protected
        output.pop()
        prefix.pop()
    assert output[:protected] == frozen[:protected] and len({item.node for item in output}) == len(output)
    return [{"id": item.node, "start": item.quote.start, "end": item.quote.end} for item in output]


def events(args, domain, nodes, queries):
    root = args.assets / EVENT_BANK / domain.lower()
    index, vec = root / "index.json", root / "event_keys.npy"
    proof = read(root / "vectors.json")
    assert sha(index) == proof["index"] and sha(vec) == proof["vectors"]["event_keys"]
    source = read(index)
    assert source["source"] == CORPORA[domain][0]
    positions = {node: i for i, node in enumerate(nodes)}
    owner = np.asarray([positions[item[0]] for item in source["events"]])
    vector = np.load(vec, allow_pickle=False).astype(np.float32)
    assert vector.shape == (len(owner), queries.shape[1]) and np.isfinite(vector).all()
    return queries @ vector.T, owner, proof


def prepare(args):
    source = args.assets / PREVIEWS
    archive_proof = read(args.assets / "groupmem-preview-consensus-20261210" / "seal.json")
    assert archive_proof["previews"] == sha(source)
    originals = {row["case"]: row for row in map(json.loads, source.open())}
    count = preview_meter(args.assets)
    packets, proofs = {}, {}
    for domain in CORPORA:
        archive, questions = domain_config(args.dataset_dir, domain)
        nodes, _, segment_owner, vectors, queries, vector_proof = source_vectors(args, archive, domain, questions)
        source_event, event_owner, event_proof = events(args, domain, nodes, queries)
        dense = queries @ vectors.T
        proofs[domain] = {"dense": vector_proof, "events": event_proof}
        for i, key in enumerate(sorted(questions)):
            case = questions[key]
            query = terms(case.query.partition(": ")[2]) - SEARCH_NOISE
            old = originals[key]
            previews = [original_preview(archive, entry) for entry in old["ids"]]
            assert count("\n".join(preview.render() for preview in previews)) == old["tokens"] <= 6800
            visible = {preview.node for preview in previews}
            lexical = archive.transcript.scores(query)
            sparse = sorted(lexical.keys() - visible, key=lambda node: (-lexical[node], node))[:DEPTH]
            semantic = rank_nodes(nodes, segment_max(dense[i], segment_owner, len(nodes)), visible, DEPTH)
            event = segment_max(source_event[i], event_owner, len(nodes))
            finite = {nodes[j] for j in np.flatnonzero(np.isfinite(event))}
            event_rank = [node for node in rank_nodes(nodes, event, visible, DEPTH) if node in finite]
            baseline = interleave(sparse, semantic, event_rank)[:DEPTH]
            shared, scoped = branches(archive, [preview.node for preview in previews], query)
            pooled = feedback_rank(archive.transcript, lexical, query, visible, shared)
            contrast = interleave(*(feedback_rank(archive.transcript, lexical, query, visible, weights)
                                    for weights in scoped))
            weights = {word: max(model.get(word, 0) for model in scoped)
                       for word in set().union(*scoped)} if scoped else shared
            variants = {
                "hybrid": (baseline, {}),
                "shared_feedback": (interleave(baseline, pooled)[:DEPTH], shared),
                "contrastive_feedback": (interleave(baseline, contrast or pooled)[:DEPTH], weights),
            }
            packets[key] = {label: {"rank": ids, "preview": pack(archive, previews, ids, query, boost, count, old["tokens"])}
                            for label, (ids, boost) in variants.items()}
            packets[key]["feedback"] = {"shared": list(shared), "scoped": [list(model) for model in scoped]}
        print(domain, len(questions), "expanded preview decks sealed", flush=True)
    assert packets.keys() == originals.keys()
    result = args.output / "packets.json"
    write(result, packets)
    write(args.output / "seal.json", {"packets": sha(result), "previews": sha(source),
                                      "tokenizer": sha(args.assets / TOKENIZER), "models": proofs, "api_calls": 0})


def audit(args):
    from measure import contains, literal_evidence

    seal = read(args.output / "seal.json")
    artifact = args.output / "packets.json"
    source = args.assets / PREVIEWS
    assert seal["packets"] == sha(artifact) and seal["previews"] == sha(source)
    assert seal["tokenizer"] == sha(args.assets / TOKENIZER)
    originals = {row["case"]: row for row in map(json.loads, source.open())}
    diagnostics = read(args.assets / MISS_AUDIT)
    assert diagnostics["previews"] == sha(source)
    missed = {case for case, record in diagnostics["cases"].items()
              if record["failure_location"] == "matching_original_outside_preview_deck"}
    assert len(missed) == 54
    rescue = read(args.assets / RESCUE_AUDIT)
    old_audit = read(args.assets / "groupmem-minilm-full-20261210" / "full" / "audit.json")
    assert rescue["baseline_sha256"] == old_audit["file_hashes"]["pairs.jsonl"]
    witnesses = {row["case"]: set(row["appended"]) for cohort in rescue["cases"].values() for row in cohort}
    assert len(witnesses) == 11 and all(witnesses.values())
    packets = read(artifact)
    assert packets.keys() == originals.keys()
    groups = defaultdict(lambda: defaultdict(Counter))
    details = {}
    count = preview_meter(args.assets)
    for domain in CORPORA:
        archive, questions = domain_config(args.dataset_dir, domain)
        tasks = {key: (domain, {"question": case.query.partition(": ")[2], "answer": case.answer})
                 for key, case in questions.items()}
        refs = literal_evidence(archive, questions, tasks)
        for key in sorted(questions):
            references = refs[key]
            nodes = set().union(*references.values())
            initial = originals[key]
            prior = initial["ids"]
            prior_ids = {row["id"] for row in prior}
            available = bool(nodes & prior_ids)
            was_shown = contains([original_preview(archive, row).quote.quote for row in prior], references)
            support = witnesses.get(key, set())
            prior_support = bool(prior_ids & support)
            evidence = packets[key]
            details[key] = {}
            for arm in ARMS:
                result = evidence[arm]
                new = result["preview"]
                protected = min(KEEP, len(prior))
                assert new[:protected] == prior[:protected]
                assert len(new) <= LIMIT and len({item["id"] for item in new}) == len(new)
                previews = [original_preview(archive, row) for row in new]
                assert count("\n".join(item.render() for item in previews)) <= initial["tokens"]
                preview_ids = {item.node for item in previews}
                hit = bool(nodes & preview_ids)
                shown = contains([item.quote.quote for item in previews], references)
                first = bool(nodes & set(result["rank"][:26]))
                broad = bool(nodes & set(result["rank"]))
                known_support = bool(preview_ids & support)
                details[key][arm] = {"source": hit, "shown": shown, "top26": first, "top240": broad,
                                     "rescue_sources": sorted(preview_ids & support)}
                labels = ["all"]
                if key in missed:
                    labels.append("missed_outside_preview")
                if support:
                    labels.append("verified_rescue_cases")
                for group in labels:
                    groups[group][arm].update(cases=1, searchable=bool(nodes), previous=available, has_source=hit,
                                             shows_phrase=shown, gained=hit and not available, lost=available and not hit,
                                             shown_gain=shown and not was_shown, shown_loss=was_shown and not shown,
                                             top26=first, top240=broad, original_witness=prior_support,
                                             any_witness=known_support, all_witnesses=bool(support) and support <= preview_ids)
    assert len(details) == len(packets)
    write(args.output / "audit.json", {"groups": groups, "cases": details, "packets": sha(artifact),
                                      "rescue_audit": sha(args.assets / RESCUE_AUDIT), "api_calls": 0})
    print(json.dumps(groups, indent=2), flush=True)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("mode", choices=("prepare", "audit"))
    for name in ("assets", "dataset-dir", "output"):
        cli.add_argument(f"--{name}", type=Path, required=True)
    args = cli.parse_args()
    args.output.mkdir(exist_ok=True, parents=True)
    if args.mode == "prepare":
        prepare(args)
    else:
        sys.path.insert(0, str(args.assets.resolve() / "groupmem-selection-fusion-20261208"))
        audit(args)


if __name__ == "__main__":
    main()
