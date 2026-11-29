"""Measure unchanged validation after catching up to unrelated events."""

import argparse
import statistics
import tempfile
import time

from quotemem_team.store import Store


def benchmark(rounds):
    workspace = "benchmark"
    with tempfile.TemporaryDirectory() as directory:
        store = Store(directory + "/checkpoints-authority")
        auth = "Bearer " + store.member(workspace, "reader", "member")
        with store.transaction(write=True) as db:
            actor = store.authenticate(db, workspace, auth)
            source = store.evidence(db, actor, {"scope": "team", "source": "benchmark", "quote": "fixture"})
            read_only, checkpointed = [store.build(db, actor, {"query": "migration"})["context_id"] for _ in range(2)]
        body = {"generation": 1}
        published = 0
        measurements = []
        for event_count in (0, 130, 1000):
            with store.transaction(write=True) as db:
                for index in range(published, event_count):
                    store.publish(db, actor, {**source, "scope": "team", "key": f"inventory-{index}",
                                              "assertion": "inventory unchanged"})
            published = event_count
            assert store.validate(workspace, auth, checkpointed, body)["status"] == "valid"
            previous, current = [], []
            for _ in range(rounds):
                start = time.perf_counter_ns()
                with store.transaction() as db:
                    reader = store.authenticate(db, workspace, auth)
                    assert store.check(db, reader, read_only, body, refresh=False)["status"] == "valid"
                previous.append((time.perf_counter_ns() - start) / 1e6)
                start = time.perf_counter_ns()
                assert store.validate(workspace, auth, checkpointed, body)["status"] == "valid"
                current.append((time.perf_counter_ns() - start) / 1e6)
            median = statistics.median(current)
            measurements.append(median)
            print(f"{event_count:>4} events  read-only {statistics.median(previous):.3f} ms  checkpointed {median:.3f} ms")
        print(f"Change after 130 events: {100 * (measurements[1] / measurements[0] - 1):+.1f}%")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rounds", type=int, default=100)
    args = parser.parse_args()
    if args.rounds < 1:
        parser.error("rounds must be positive")
    benchmark(args.rounds)
