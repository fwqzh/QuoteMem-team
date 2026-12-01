"""Measure a fixed mixed-language selector as the Room corpus grows."""

import argparse
import json
import math
import tempfile
from pathlib import Path
from time import perf_counter_ns

from quotemem_team import memory_index, rooms, semantic
from quotemem_team.store import Store


QUERY = "DFX 连接池回滚 rootcause"


def p95(values):
    return round(sorted(values)[math.ceil(len(values) * 0.95) - 1] / 1e6, 3)


def timed(values, call):
    start = perf_counter_ns()
    result = call()
    values.append(perf_counter_ns() - start)
    return result


def sample(count, repetitions, *, hybrid=False):
    with tempfile.TemporaryDirectory(prefix="qm-room-index-") as folder:
        store = Store(Path(folder) / "authority")
        try:
            return run(store, count, repetitions, hybrid=hybrid)
        finally:
            store.close()


def run(store, count, repetitions, *, hybrid=False):
    workspace = "dfx-workspace"
    owner = store.member(workspace, "author", "admin")
    reader = store.member(workspace, "reader", "member")
    options = {}
    if hybrid:
        options["semantic_query"] = semantic.Query(semantic.VECTOR.pack(*([1 / 32] * 1024)), semantic.ASYMMETRIC)
        orthogonal = semantic.VECTOR.pack(*([1 / 32, -1 / 32] * 512))
    with store.transaction(write=True) as db:
        author = store.authenticate(db, workspace, f"Bearer {owner}")
        viewer = store.authenticate(db, workspace, f"Bearer {reader}")
        for room in ("dfx", "other"):
            rooms.create(db, author, {"room_id": room})
        rooms.set_member(db, author, "dfx", "reader", "member")
        evidence = store.evidence(db, author, {"quote": "synthetic fixture", "source": "benchmark",
                                              "scope": "team"})["evidence_id"]
        # Bulk seed exact revisions and postings through the same authority.
        # Keep the query selectivity fixed and put a second exact-looking item
        # in a room this reader cannot access.
        for position in range(count - 1):
            memory = f"noise-{position}"
            revision = f"revision-{position}"
            db.execute("INSERT INTO memories(id,workspace,owner,scope,key) VALUES (?,?,?,?,?)",
                       (memory, workspace, "", "room:dfx", f"note-{position}"))
            db.execute("INSERT INTO versions(id,memory_id,assertion,evidence_id,author,kind) VALUES (?,?,?,?,?,?)",
                       (revision, memory, "缓存刷新和定期检查", evidence, "author", "decision"))
            memory_index.replace_head(db, memory, revision)
            if hybrid:
                db.execute("INSERT INTO room_memory_vectors(revision_id,workspace,room_id,vector,space) VALUES (?,?,?,?,?)",
                           (revision, workspace, "dfx", orthogonal, semantic.ASYMMETRIC))
        hit = {}
        for room in ("dfx", "other"):
            source = store.evidence(db, author, {"quote": "DFX 连接池回滚已验证 rootcause", "source": "fixture:1",
                                                 "scope": f"room:{room}", "evidence_mode": "quote"})["evidence_id"]
            hit[room] = store.publish(db, author, {"key": "rootcause", "assertion": "DFX 连接池回滚已验证 rootcause",
                                                   "scope": f"room:{room}", "evidence_id": source})
            hit[room]["source"] = source
            if hybrid:
                db.execute("INSERT INTO room_memory_vectors(revision_id,workspace,room_id,vector,space) VALUES (?,?,?,?,?)",
                           (hit[room]["revision_id"], workspace, room,
                            options["semantic_query"].vector, semantic.ASYMMETRIC))
        view = store.build(db, viewer, {"room_id": "dfx", "query": QUERY, "max_items": 5, "shared_only": True},
                           **options)

    with store.transaction() as db:
        stats = {}
        measured = store.select(db, viewer, QUERY, 4096, max_items=5, shared_only=True, room="dfx", stats=stats, **options)
        before = [item["revision_id"] for item in measured]
        assert before[0] == hit["dfx"]["revision_id"] and hit["other"]["revision_id"] not in before
        assert len(before) == (min(count, 5) if hybrid else 1)
        plans = db.execute(
            "EXPLAIN QUERY PLAN WITH " + memory_index.MATCHES + " SELECT id FROM candidates",
            {"workspace": workspace, **memory_index.search_args(db, viewer, "dfx", {"dfx"}, (), True)},
        )
        assert any("SEARCH p USING PRIMARY KEY" in row[3] for row in plans)
    recall, validate, refresh = [], [], []
    ref, generation = view["context_id"], {"generation": 1}
    for _ in range(repetitions):
        with store.transaction() as db:
            timed(recall, lambda: store.select(db, viewer, QUERY, 4096, max_items=5, shared_only=True, room="dfx", **options))
            validation = timed(validate, lambda: store.check(db, viewer, ref, generation, refresh=False))
            assert validation["status"] == "valid"
        with store.transaction(write=True) as db:
            steady = timed(refresh, lambda: store.check(db, viewer, ref, generation, refresh=True))
            assert steady["order"] == before and not steady["remove"] and not steady["upsert"]
    with store.transaction(write=True) as db:
        store.withdraw(db, author, hit["dfx"]["source"])
    start = perf_counter_ns()
    with store.transaction(write=True) as db:
        delta = store.check(db, viewer, ref, generation, refresh=True)
        assert delta["remove"] == [hit["dfx"]["revision_id"]]
        assert all(item in delta["order"] for item in before[1:])
        assert len(delta["order"]) == (min(count - 1, 5) if hybrid else 0)
    return {"room_memories": count, "repetitions": repetitions, "mode": "hybrid" if hybrid else "keyword",
            "search_p95_ms": p95(recall), "validate_p95_ms": p95(validate),
            "refresh_p95_ms": p95(refresh), "candidates": stats["candidates"],
            "withdrawal_commit_to_refreshed_context_ms": round((perf_counter_ns() - start) / 1e6, 3)}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sizes", type=int, nargs="+", default=[1000, 10000, 50000])
    parser.add_argument("--repetitions", type=int, default=100)
    parser.add_argument("--hybrid", action="store_true", help="Use precomputed 1024-dimensional embeddings")
    args = parser.parse_args()
    if min(args.sizes) < 1 or args.repetitions < 1:
        parser.error("sizes and repetitions must be positive")
    for size in args.sizes:
        print(json.dumps(sample(size, args.repetitions, hybrid=args.hybrid)), flush=True)
