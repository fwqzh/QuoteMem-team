"""Replay relation-index retrieval while protecting every original reader passage."""

import argparse
from collections import Counter, defaultdict
from contextlib import closing
import json
from pathlib import Path
import sys

from examples.groupmem import CORPORA
from examples.groupmem_claim_review import ReviewSources
from examples.groupmem_local_evidence_answer_trial import EXTRA_TOKENS, count_passages
from examples.groupmem_phrase_paths_trial import freeze, read, sha, tasks_for, transcript
from examples.groupmem_relation_index import RelationIndex, requested, source_relations
from examples.groupmem_source_spans import SourceSpan


MAX_ADDITIONS = 4
ARMS = ("lexical", "relation")


def protect(prefix, hits, known, count, left):
    """Add complete hits within the available token budget without rewriting the prefix."""
    present, added = set(known), []
    start = count(prefix)
    for hit in hits:
        if any(excerpt.message.node in present for excerpt in hit.excerpts):
            continue
        excerpts = [excerpt.render() for excerpt in hit.excerpts]
        if sum(len(group) for group in added) + len(excerpts) > MAX_ADDITIONS:
            continue
        candidate = [*prefix, *(block for group in added for block in group), *excerpts]
        if count(candidate) - start <= left:
            added.append(excerpts)
            present.update(excerpt.message.node for excerpt in hit.excerpts)
    return added


def counter(assets):
    from paired import load

    module = load("relation_index_tokenizer", assets / "groupmem-conversation-windows-20261205/prepare.py")
    measure = module.counter(assets / "groupmem-main-52e2c3d-full-20261208/tokenizer.zip")

    def count(passages):
        return count_passages(measure, passages)

    return count


def prepare(assets, output, baseline):
    count = counter(assets)
    traces = {}
    for domain in sorted(CORPORA):
        archive = transcript(domain)
        resolver = ReviewSources(archive)
        source = tasks_for(domain)
        question = {case: item["question"] for case, (_, item) in source.items()}
        result = {}
        with closing(RelationIndex(archive)) as browser:
            for case in sorted(question):
                prior = baseline[case]
                context = prior["evidence"]
                assert count(context) == prior["reader_tokens"]
                known = {item["node"] for item in resolver.packets(context)} | set(prior["opened"])
                left = EXTRA_TOKENS - prior["supplement_tokens"]
                packets = {}
                for name in ARMS:
                    hits = browser.retrieve(question[case], known, typed=name == "relation")
                    packets[name] = protect(context, hits, known, count, left)
                result[case] = packets
        path = output / f"{domain.lower()}-packets.json"
        freeze(path, result)
        traces[path.name] = sha(path)
        print(f"Sealed {len(result)} {domain} packets.", flush=True)
    freeze(output / "packets.json", traces)


def checked_excerpt(text, archive):
    header, body = text.split("\n", 1)
    node, location = header.rsplit(" / ", 2)[-2:]
    start, end = map(int, location.removeprefix("chars ").removesuffix("]").split(":"))
    source = archive.transcript.by_node[node]
    assert 0 <= start < end <= len(source.text)
    assert SourceSpan(source, start, end).render() == text
    return source, body


def audit(assets, output, baseline):
    from measure import contains, literal_evidence

    count = counter(assets)
    groups = defaultdict(Counter)
    for file, fingerprint in read(output / "packets.json").items():
        path = output / file
        assert sha(path) == fingerprint
        domain = file.split("-")[0].title()
        archive = transcript(domain)
        resolver = ReviewSources(archive)
        tasks = tasks_for(domain)
        clues = literal_evidence(archive, tasks, tasks)
        packets = read(path)
        assert packets.keys() == tasks.keys()
        for case, arms in packets.items():
            row = baseline[case]
            context = row["evidence"]
            left = EXTRA_TOKENS - row["supplement_tokens"]
            available = {item["node"] for item in resolver.packets(context)} | set(row["opened"])
            wanted = set(requested(tasks[case][1]["question"]))
            before = count(context)
            assert before == row["reader_tokens"]
            targets = (groups["all"], groups[row["category"]])
            eligible = bool(clues[case]) and not contains(context, clues[case])
            for group in targets:
                group["n"] += 1
                group["has_requested_relation"] += bool(wanted)
                group["unseen_literal"] += eligible
                group["unseen_literal_previous_miss"] += eligible and not row["correct"]
            for name in ARMS:
                extras = []
                used = set(available)
                for batch in arms[name]:
                    sources = [checked_excerpt(text, archive) for text in batch]
                    assert 1 <= len(sources) <= 2
                    for message, body in sources:
                        assert message.node not in used
                        used.add(message.node)
                        if name == "relation":
                            assert wanted.intersection(source_relations(body))
                    if len(sources) == 2:
                        parent, child = (source for source, _ in sources)
                        assert parent.channel == child.channel and child.parent == parent.node and child.time > parent.time
                    extras.extend(batch)
                tokens = count([*context, *extras]) - before
                assert len(extras) <= MAX_ADDITIONS and 0 <= tokens <= left
                new = eligible and contains(extras, clues[case])
                for group in targets:
                    group[f"{name}_source_clauses"] += len(extras)
                    group[f"{name}_tokens"] += tokens
                    group[f"{name}_changed"] += bool(extras)
                    group[f"{name}_new_literals"] += new
                    group[f"{name}_new_literals_previous_miss"] += new and not row["correct"]
                    group[f"{name}_reply_pairs"] += sum(len(entry) == 2 for entry in arms[name])
            left_hit, right_hit = (eligible and contains([text for group in arms[name] for text in group], clues[case])
                                   for name in ARMS)
            for group in targets:
                group["relation_only"] += right_hit and not left_hit
                group["lexical_only"] += left_hit and not right_hit
                group["relation_only_previous_miss"] += right_hit and not left_hit and not row["correct"]
                group["lexical_only_previous_miss"] += left_hit and not right_hit and not row["correct"]
    assert groups["all"]["n"] == len(baseline) == 715
    freeze(output / "audit.json", groups)
    print(json.dumps(groups, indent=2), flush=True)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("stage", choices=("prepare", "audit"))
    cli.add_argument("--assets", required=True, type=Path)
    cli.add_argument("--output", required=True, type=Path)
    args = cli.parse_args()
    assets, output = args.assets.resolve(), args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    sys.path.insert(0, str(assets / "groupmem-selection-fusion-20261208"))
    sys.path.insert(0, str(assets / "groupmem-scoped-followup-20261208"))
    prior = assets / "groupmem-minilm-full-20261210/full"
    source = prior / "pairs.jsonl"
    assert sha(source) == read(prior / "audit.json")["file_hashes"]["pairs.jsonl"]
    rows = [json.loads(line) for line in source.read_text().splitlines()]
    baseline = {row["case"]: row for row in rows}
    assert len(rows) == len(baseline) == 715
    freeze(output / "protocol.json", {
        "policy": "keep full baseline, use leftover tokens for new original clauses",
        "base": sha(source), "limits": {"source_clauses": MAX_ADDITIONS, "total_supplement_tokens": EXTRA_TOKENS},
        "code_sha256": {str(file): sha(file) for file in (Path(__file__), Path("examples/groupmem_relation_index.py"))},
        "paid_trial_gate": "five newly exposed reference phrases on independently answered previous misses",
        "prepare_inputs": "question and original evidence", "api_calls": 0,
    })
    action = prepare if args.stage == "prepare" else audit
    action(assets, output, baseline)


if __name__ == "__main__":
    main()
