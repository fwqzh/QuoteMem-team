"""Compare validated reuse against full selection in a sparse-write workload."""

import argparse
import statistics
import tempfile
import time

from quotemem_team.store import Store


def run(records, rounds):
    with tempfile.TemporaryDirectory() as folder:
        store = Store(folder + "/bench-authority")
        author = {"workspace": "bench", "principal": "writer", "role": "member"}
        reader = {"workspace": "bench", "principal": "reader", "role": "member"}
        query, budget, limit = "release migration", 4096, 5
        with store.transaction(write=True) as db:
            source = store.evidence(db, author, {"scope": "team", "quote": "Benchmark evidence",
                                                "source": "benchmark"})
            for index in range(records):
                store.publish(db, author, {**source, "scope": "team", "key": f"baseline-{index:07}",
                                           "assertion": "release migration ready"})
            view = store.build(db, reader, {"query": query, "budget_bytes": budget,
                                            "max_items": limit})
        reused, fresh = [], []
        for index in range(rounds):
            with store.transaction(write=True) as db:
                store.publish(db, author, {**source, "scope": "team", "key": f"later-{index:07}",
                                           "assertion": "migration"})
            with store.transaction(write=True) as db:
                start = time.perf_counter()
                refreshed = store.check(db, reader, view["context_id"], {"generation": 1},
                                        refresh=True)
                reused.append(time.perf_counter() - start)
                start = time.perf_counter()
                selected = store.select(db, reader, query, budget, max_items=limit)
                fresh.append(time.perf_counter() - start)
            assert refreshed["generation"] == view["generation"]
            assert refreshed["order"] == [row["revision_id"] for row in selected]
        print(f"{records} starting memories, {rounds} shared lower-ranking writes")
        print(f"Median refresh {statistics.median(reused)*1000:.3f} ms")
        print(f"Median full selection {statistics.median(fresh)*1000:.3f} ms")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--records", type=int, default=1000)
    parser.add_argument("--rounds", type=int, default=30)
    args = parser.parse_args()
    if args.records < 5 or args.rounds < 1:
        parser.error("Need at least 5 records and one round")
    run(args.records, args.rounds)
