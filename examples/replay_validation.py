"""Replay mixed writes against the public context semantics and a full-selection oracle."""

import argparse
import json
import random
import statistics
import tempfile
import time
from collections import Counter

from quotemem_team import journal, rooms
from quotemem_team.store import Problem, Store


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
    (principal("bob"), {"query": "team decisions now", "max_items": 4, "shared_only": True}),
]


class Workload:
    def __init__(self, store, seed):
        self.store = store
        self.random = random.Random(seed)
        self.heads = {}
        self.sources = {}
        self.restricted_versions = {}
        self.room_versions = set()
        self.room_readers = {"alice", "bob"}
        self.admin = {**principal("operator"), "role": "admin"}

    def publish(self, db, actor, scope, key, assertion):
        owner = actor["principal"]
        namespace = scope, key, owner if scope == "private" else ""
        _, revision = self.heads.get(namespace, (None, None))
        source = self.store.evidence(db, actor, {
            "scope": scope, "quote": f"{key} source", "source": f"replay:{key}",
        })["evidence_id"]
        result = self.store.publish(db, actor, {
            "scope": scope, "key": key, "assertion": assertion, "evidence_id": source,
            "expected_revision_id": revision, "allow_declared": True,
            "kind": "decision" if len(self.sources) % 5 == 0 else "observation",
        }, propose_shared=True)
        revision = result["revision_id"]
        if result.get("state") == "proposed":
            self.store.manage_version(db, actor, revision, confirm=True)
        self.heads[namespace] = (source, revision)
        self.sources[source] = actor, revision, scope
        if scope == "private":
            self.restricted_versions[revision] = owner
        elif scope == "room:backend":
            self.room_versions.add(revision)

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
        if step % 31 == 0:
            if "bob" in self.room_readers:
                rooms.set_member(db, self.admin, "backend", "bob", "remove")
                self.room_readers.remove("bob")
            else:
                rooms.set_member(db, self.admin, "backend", "bob", "member")
                self.room_readers.add("bob")
            return "room_membership"
        if step % 17 == 0 and self.sources:
            # Prefer active sources so restrictions test selection as well as history.
            restrict = step % 2 == 1
            candidates = {source: details for source, details in self.sources.items()
                          if not restrict or details[2] == "team"}
            if candidates:
                active = [source for source, _ in self.heads.values() if source in candidates]
                source = self.random.choice(active or list(candidates))
                actor, revision, _ = self.sources.pop(source)
                self.restricted_versions[revision] = None
                if restrict:
                    self.store.restrict_evidence(db, actor, source)
                    return "restrict"
                self.store.withdraw(db, actor, source)
                return "withdraw"
        writer = principal(self.random.choice(["alice", "bob", "carol"]))
        scope = self.random.choice(["team", "team", "private", "room:backend"])
        if scope != "private":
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
        store = ReplayStore(directory + "/workspace-authority")
        workload = Workload(store, seed)
        store.join("replay", ["operator:admin", "alice:member", "bob:member", "carol:member"])
        with store.transaction(write=True) as db:
            rooms.create(db, workload.admin, {"room_id": "backend"})
            for member in sorted(workload.room_readers):
                rooms.set_member(db, workload.admin, "backend", member, "member")
            views = [store.build(db, actor, selector) for actor, selector in READERS]
        last_sequence = 0
        for step in range(1, rounds + 1):
            with store.transaction(write=True) as db:
                event = workload.apply(db, step)
                writes[event] += 1
            with store.transaction(write=True) as db:
                sequence = journal.watermark(db, "replay")
                for (actor, selector), view in zip(READERS, views):
                    ref, generation, before = view["context_id"], view["generation"], view["items"]
                    start = time.perf_counter_ns()
                    expected = Store.select(
                        db, actor, selector["query"], selector.get("budget_bytes", 4096),
                        max_items=selector.get("max_items"), required_keys=selector.get("required_keys", ()),
                        shared_only=selector.get("shared_only", False),
                    )
                    oracle_ms.append((time.perf_counter_ns() - start) / 1e6)
                    prior = store.selections
                    start = time.perf_counter_ns()
                    audience_changed = event == "room_membership" and actor["principal"] == "bob"
                    try:
                        delta = store.check(db, actor, ref, {"generation": generation}, refresh=True)
                    except Problem as error:
                        if not audience_changed or (error.status, error.code) != (410, "context_audience_changed"):
                            raise
                        rebuilt = store.build(db, actor, selector)
                        actual = rebuilt["items"]
                        view.update(rebuilt)
                        checks["audience_rebuilds"] += 1
                        signaled = expected != before
                        by_id = {item["revision_id"]: item for item in actual}
                    else:
                        if audience_changed:
                            raise AssertionError(f"seed={seed} step={step}: a stale audience handle was accepted")
                        by_id = {item["revision_id"]: item for item in before}
                        for revision in delta["remove"]:
                            del by_id[revision]
                        by_id.update((item["revision_id"], item) for item in delta["upsert"])
                        actual = [by_id[revision] for revision in delta["order"]]
                        signaled = delta["generation"] != generation
                        view.update(generation=delta["generation"], items=actual)
                    refresh_ms.append((time.perf_counter_ns() - start) / 1e6)
                    changed = expected != before
                    checks["freshness_misses"] += changed and not signaled
                    checks["unnecessary_refreshes"] += signaled and not changed
                    checks["different_output"] += actual != expected or len(by_id) != len(actual)
                    checks["changed"] += changed
                    checks["unchanged"] += not changed
                    checks["full_selections"] += store.selections - prior
                    checks["workspace_watermark_selections"] += sequence != last_sequence
                    # The authorization fixture is independent of the selection oracle.
                    forbidden = {revision for revision, owner in workload.restricted_versions.items()
                                 if owner != actor["principal"]}
                    if actor["principal"] not in workload.room_readers:
                        forbidden.update(workload.room_versions)
                    if selector.get("shared_only"):
                        forbidden.update(workload.restricted_versions)
                    if forbidden:
                        checks["reads_with_forbidden_revisions"] += 1
                        checks["unauthorized_outputs"] += bool(forbidden & by_id.keys())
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
