"""Replay mixed writes against the public context semantics and a full-selection oracle."""

import argparse
import json
import random
import statistics
import tempfile
import time
from collections import Counter

from quotemem_team import journal, publications, rooms
from quotemem_team.store import Store


class ReplayStore(Store):
    selections = 0

    @classmethod
    def select(cls, *args, **kwargs):
        cls.selections += 1
        return Store.select(*args, **kwargs)


def principal(name):
    return {"workspace": "replay", "principal": name, "role": "member"}


READERS = [
    (principal("alice"), {"query": "release migration", "max_items": 3}),
    (principal("bob"), {"query": "research methods", "budget_bytes": 900}),
    (principal("bob"), {"query": "release", "required_keys": ["decision"], "max_items": 2}),
    (principal("carol"), {"query": "approval", "budget_bytes": 750, "max_items": 2}),
    (principal("carol"), {"query": "never written", "max_items": 1}),
]


class Workload:
    def __init__(self, store, seed):
        self.store = store
        self.random = random.Random(seed)
        self.heads = {}
        self.sources = {}
        self.restricted_versions = {}
        self.room_versions = set()
        self.carol_member = False
        for reader in ("alice", "bob", "carol"):
            store.member("replay", reader, "member")
        with store.transaction(write=True) as db:
            self.room = rooms.list_rooms(db, principal("alice"))["items"][0]["room_id"]
            rooms.set_room_member(db, principal("alice"), self.room, "bob", "member")

    def publish(self, db, actor, scope, key, assertion):
        owner = actor["principal"]
        namespace = scope, key, owner if scope == "private" else ""
        previous_source, previous = self.heads.get(namespace, (None, None))
        if previous_source in self.sources:
            self.sources.pop(previous_source)
        if scope == "team":
            result = publications.publish(db, actor, {
                "room_id": self.room, "key": key, "assertion": assertion,
                "source": f"replay:{key}", "expected_version_id": previous,
            })
            revision = source = result["version_id"]
            publications.manage(db, actor, revision, confirm=True)
            self.room_versions.add(revision)
        else:
            source = self.store.evidence(db, actor, {
                "quote": f"{key} source", "source": f"replay:{key}",
            })["evidence_id"]
            result = self.store.publish(db, actor, {
                "key": key, "assertion": assertion, "evidence_id": source,
                "expected_revision_id": previous,
            })
            revision = result["revision_id"]
            self.restricted_versions[revision] = owner
        self.heads[namespace] = (source, revision)
        self.sources[source] = actor, revision, namespace

    def forbidden(self, actor):
        name = actor["principal"]
        inactive = {revision for revision, owner in self.restricted_versions.items() if owner != name}
        if name == "carol" and not self.carol_member:
            return inactive | self.room_versions
        return inactive

    def apply(self, db, step):
        if step == 3:
            self.publish(db, principal("alice"), "team", "decision", "keep existing schedule")
            return "required_key_arrived"
        if step % 97 == 0:
            writer = principal("alice")
            for index in range(132):
                self.publish(db, writer, "team", f"status-{index:03}", "unchanged inventory")
            return "event_burst"
        if step % 41 == 0:
            journal.compact(db, "replay", keep=0)
            return "journal_compacted"
        if step % 17 == 0 and step % 2 == 1:
            self.carol_member = not self.carol_member
            role = "member" if self.carol_member else "remove"
            rooms.set_room_member(db, principal("alice"), self.room, "carol", role)
            return "room_membership"
        if step % 17 == 0 and self.sources:
            source = self.random.choice(list(self.sources))
            actor, revision, namespace = self.sources.pop(source)
            self.restricted_versions[revision] = None
            if namespace[0] == "team":
                publications.manage(db, actor, revision, confirm=False)
                self.heads.pop(namespace)
            else:
                self.store.withdraw(db, actor, source)
            return "withdraw"
        writer = principal(self.random.choice(["alice", "bob", "carol"]))
        scope = self.random.choice(["team", "team", "private"])
        if scope == "team":
            writer = principal("alice")
        key = f"{scope}-{writer['principal']}-{self.random.randrange(48):02}"
        assertion = self.random.choice(["release migration", "research methods", "approval", "inventory"])
        padding = self.random.choice([0, 18, 230, 600])
        self.publish(db, writer, scope, key, assertion + " " + "测" * padding)
        return "publish"


def replay(seed, rounds):
    checks = Counter()
    writes = Counter()
    refresh_ms = []
    oracle_ms = []
    with tempfile.TemporaryDirectory() as directory:
        store = ReplayStore(directory + "/workspace.sqlite3")
        workload = Workload(store, seed)
        with store.transaction(write=True) as db:
            views = [store.build(db, actor, selector) for actor, selector in READERS]
        last_sequence = 0
        for step in range(1, rounds + 1):
            with store.transaction(write=True) as db:
                writes[workload.apply(db, step)] += 1
            with store.transaction(write=True) as db:
                sequence = journal.watermark(db, "replay")
                for (actor, selector), view in zip(READERS, views):
                    ref, generation, before = view["context_id"], view["generation"], view["items"]
                    start = time.perf_counter_ns()
                    expected = Store.select(
                        db, actor, selector["query"], selector.get("budget_bytes", 4096),
                        max_items=selector.get("max_items"), required_keys=selector.get("required_keys", ()),
                    )
                    oracle_ms.append((time.perf_counter_ns() - start) / 1e6)
                    prior = store.selections
                    start = time.perf_counter_ns()
                    delta = store.check(db, actor, ref, {"generation": generation}, refresh=True)
                    refresh_ms.append((time.perf_counter_ns() - start) / 1e6)
                    by_id = {item["revision_id"]: item for item in before}
                    for revision in delta["remove"]:
                        del by_id[revision]
                    by_id.update((item["revision_id"], item) for item in delta["upsert"])
                    actual = [by_id[revision] for revision in delta["order"]]
                    changed = expected != before
                    signaled = delta["generation"] != generation
                    checks["freshness_misses"] += changed and not signaled
                    checks["unnecessary_refreshes"] += signaled and not changed
                    checks["different_output"] += actual != expected or len(by_id) != len(actual)
                    checks["changed"] += changed
                    checks["unchanged"] += not changed
                    checks["full_selections"] += store.selections - prior
                    checks["workspace_watermark_selections"] += sequence != last_sequence
                    # The authorization fixture is independent of the selection oracle.
                    forbidden = workload.forbidden(actor)
                    if forbidden:
                        checks["reads_with_forbidden_revisions"] += 1
                        checks["unauthorized_outputs"] += bool(forbidden & by_id.keys())
                    view.update(generation=delta["generation"], items=actual)
                    if any(checks[key] for key in (
                        "freshness_misses", "unnecessary_refreshes", "different_output", "unauthorized_outputs",
                    )):
                        raise AssertionError(f"seed={seed} step={step} seq={sequence} "
                                             f"actor={actor['principal']} selector={selector} {dict(checks)}")
                last_sequence = sequence
    return {
        "seed": seed, "rounds": rounds, "requests": len(READERS) * rounds,
        "events": dict(writes), "counts": dict(checks),
        "median_refresh_ms": round(statistics.median(refresh_ms), 3),
        "median_oracle_ms": round(statistics.median(oracle_ms), 3),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=742)
    parser.add_argument("--rounds", type=int, default=220)
    args = parser.parse_args()
    if args.rounds < 1:
        parser.error("--rounds must be positive")
    print(json.dumps(replay(args.seed, args.rounds), indent=2, sort_keys=True))
