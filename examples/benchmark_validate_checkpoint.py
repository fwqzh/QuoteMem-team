"""Compare durable validation checkpoints with the previous read-only behavior."""

import argparse
import statistics
import tempfile
from time import perf_counter_ns

from quotemem_team import legacy_rooms
from quotemem_team.store import Store


def benchmark(rounds):
    with tempfile.TemporaryDirectory() as directory:
        store = Store(directory + "/checkpoint.sqlite3")
        authorization = "Bearer " + store.member("demo", "alice", "member")
        with store.transaction(write=True) as db:
            alice = store.authenticate(db, "demo", authorization)
            evidence = store.evidence(db, alice, {"scope": "team", "source": "fixture", "quote": "notes"})
            baseline, checkpointed = [
                store.build(db, alice, {"query": "migration"})["context_id"] for _ in range(2)
            ]

        request = {"generation": 1}
        published = 0
        for total in (0, 129, 1000):
            with store.transaction(write=True) as db:
                for index in range(published, total):
                    result = store.publish(db, alice, {**evidence, "scope": "team",
                                                       "key": f"note-{index}", "assertion": "unrelated"})
                    legacy_rooms.project_team_write(db, alice, result["revision_id"])
            published = total
            # Measure the steady state after one correctness-checked catch-up.
            assert store.validate("demo", authorization, checkpointed, request)["status"] == "valid"
            previous, current = [], []
            for _ in range(rounds):
                start = perf_counter_ns()
                with store.transaction() as db:
                    actor = store.authenticate(db, "demo", authorization)
                    assert store.check(db, actor, baseline, request, refresh=False)["status"] == "valid"
                previous.append((perf_counter_ns() - start) / 1e6)
                start = perf_counter_ns()
                assert store.validate("demo", authorization, checkpointed, request)["status"] == "valid"
                current.append((perf_counter_ns() - start) / 1e6)
            print(f"{total:>4} events  previous {statistics.median(previous):.3f} ms  "
                  f"checkpointed {statistics.median(current):.3f} ms")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rounds", type=int, default=30)
    args = parser.parse_args()
    if args.rounds < 1:
        parser.error("--rounds must be positive")
    benchmark(args.rounds)
