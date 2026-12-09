"""Replay deeper semantic candidates from saved GroupMemBench Team room vectors."""

import argparse
from contextlib import closing
import json
from pathlib import Path
import sqlite3

import numpy as np

from examples.groupmem import ROOM, WORKSPACE, questions
from examples.groupmem_bridges import parse_selection, selected_quotes, selector_request
from examples.groupmem_investigator import compact
from quotemem_team import semantic


def dense_order(documents, queries, *, depth):
    """Rank normalized Team query and room vectors, preserving stable ties."""
    if documents.ndim != 2 or queries.ndim != 2 or documents.shape[1] != queries.shape[1]:
        raise ValueError("Document and query vectors must share one embedding space")
    return np.argsort(-(queries @ documents.T), axis=1, kind="stable")[:, :depth]


def fit_query_projection(queries, sources, *, penalty=2.0):
    """Fit a regularized adjustment from source descriptions to their original-message vectors.

    A separate validation set determines how much of the adjustment to use.
    Only queries change; stored room vectors keep their original embedding space.
    """
    if queries.ndim != 2 or not len(queries) or queries.shape != sources.shape:
        raise ValueError("Expected paired description and source vectors")
    if not np.isfinite(penalty) or penalty <= 0:
        raise ValueError("The ridge penalty must be positive and finite")
    center = queries.mean(axis=0)
    centered = queries - center
    shift = sources - queries
    offset = shift.mean(axis=0)
    identity = np.eye(queries.shape[1], dtype=centered.dtype)
    weights = np.linalg.solve(centered.T @ centered + penalty * identity, centered.T @ (shift - offset))
    return weights, offset - center @ weights


def draft_followups(nodes, documents, questions, drafts, excluded, use_draft, *, depth=26):
    """Interleave ordinary and draft-assisted searches over the same caller-visible room vectors.

    Inputs are normalized embeddings. A draft is only a search key. Results contain
    original source IDs and skip the evidence already displayed in that case.
    """
    if depth < 0 or len(nodes) != len(documents) or len(set(nodes)) != len(nodes):
        raise ValueError("Expected distinct source IDs aligned with document vectors and nonnegative depth")
    if questions.ndim != 2 or questions.shape != drafts.shape or not (
            len(questions) == len(excluded) == len(use_draft)):
        raise ValueError("Each question needs a draft vector, exclusion set and routing decision")
    scan = min(len(nodes), depth + max(map(len, excluded), default=0))
    ordinary = dense_order(documents, questions, depth=scan)
    expanded = dense_order(documents, (questions + drafts) / 2, depth=scan)
    rows = []
    for before, after, seen, active in zip(ordinary, expanded, excluded, use_draft, strict=True):
        first = [nodes[i] for i in before if nodes[i] not in seen][:depth]
        second = [nodes[i] for i in after if nodes[i] not in seen][:depth] if active else first
        # Both ranked lists use the same visible corpus, giving them equal lengths.
        merged = dict.fromkeys(node for pair in zip(first, second, strict=True) for node in pair)
        rows.append({"question": first, "draft_blend": second, "interleaved": list(merged)[:depth]})
    return rows


def export_cached_room(db, cases, existing, *, depth=40, limit=24):
    """Load only current published fixture-room heads and its cached query vectors."""
    vectors = db.execute(
        "SELECT e.source,v.assertion,d.vector FROM room_memory_vectors d "
        "JOIN versions v ON v.id=d.revision_id JOIN memories m ON m.id=v.memory_id AND m.current=v.id "
        "JOIN evidence e ON e.id=v.evidence_id WHERE d.workspace=? AND d.room_id=? AND d.space=? "
        "AND m.workspace=d.workspace AND m.scope=? AND e.workspace=m.workspace AND e.scope=m.scope "
        "AND e.withdrawn=0 AND v.state='confirmed' ORDER BY v.id",
        (WORKSPACE, ROOM, semantic.ASYMMETRIC, f"room:{ROOM}"),
    ).fetchall()
    if not vectors:
        raise ValueError("No saved vectors for the benchmark room")
    known = dict(db.execute(
        "SELECT c.query,q.vector FROM context_query_vectors q JOIN contexts c ON c.id=q.context_id "
        "JOIN context_room_filters rf ON rf.context_id=c.id WHERE c.workspace=? AND rf.room_id=? AND q.space=? ORDER BY c.id",
        (WORKSPACE, ROOM, semantic.ASYMMETRIC),
    ).fetchall())
    if any(case.query not in known for case in cases):
        raise ValueError("The benchmark cache does not cover all selected queries")
    dimensions = len(vectors[0][2]) // 4
    docs = np.frombuffer(b"".join(item[2] for item in vectors), dtype="<f4").reshape(len(vectors), dimensions)
    query = np.frombuffer(b"".join(known[case.query] for case in cases), dtype="<f4").reshape(len(cases), dimensions)
    records = [f"{source}\n{assertion}" for source, assertion, _ in vectors]
    candidates = {}
    for case, order in zip(cases, dense_order(docs, query, depth=depth), strict=True):
        old = set(existing[case.case_id])
        passages = dict.fromkeys(records[index] for index in order if records[index] not in old)
        candidates[case.case_id] = list(passages)[:limit]
    return candidates


def select_dense_sources(question, asker, initial, candidates, call, token_count, count_context, *, reader_cap=6500):
    quotes = [{"id": f"source-{number}", "quote": passage} for number, passage in enumerate(candidates, 1)]
    system, prompt, supplied = selector_request(question, asker, initial, quotes, token_count)
    if not supplied:
        return initial
    ids = parse_selection(call(system, prompt))
    additions = selected_quotes(supplied, ids)
    return compact(initial, additions, count_context, max(reader_cap, count_context(initial)))


def main():
    from examples.groupmem_judge import prepare_replay

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset-dir", type=Path, required=True)
    parser.add_argument("--baseline", type=Path, required=True)
    parser.add_argument("--fixture-db", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.output.exists():
        parser.error("--output must be a new file")
    bundle = json.loads(args.baseline.read_text())
    arm = "message_thread_hybrid"
    prepare_replay(args.dataset_dir, bundle, arm)
    cases = list(questions(args.dataset_dir, bundle["domain"], bundle.get("per_type")))
    with closing(sqlite3.connect(args.fixture_db.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        passages = export_cached_room(db, cases, bundle[arm])
    with args.output.open("x", encoding="utf-8") as target:
        json.dump(passages, target, ensure_ascii=False)
        target.write("\n")


if __name__ == "__main__":
    main()
