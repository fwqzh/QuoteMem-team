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
