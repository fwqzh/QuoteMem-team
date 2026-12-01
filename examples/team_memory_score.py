"""Score team memory: GroupMemBench accuracy multiplied by permission correctness.

The correctness half runs deterministic local scenarios over the real HTTP
surface. It does not call a model. The accuracy half reads GroupMemBench
result JSONL files produced by ``examples.groupmem_judge``.
"""

import argparse
import json
import threading
from http.server import ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from quotemem_team.__main__ import handler
from quotemem_team.client import apply_context_patch
from quotemem_team.store import Store, encode


class ScenarioFailure(AssertionError):
    pass


def check(condition, message):
    if not condition:
        raise ScenarioFailure(message)


class Harness:
    def __init__(self):
        self.folder = TemporaryDirectory(prefix="tms-")
        self.store = Store(Path(self.folder.name))
        self.admin = self.store.member("project", "lead", "admin")
        self.alice = self.store.member("project", "alice", "member")
        self.bob = self.store.member("project", "bob", "member")
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), handler(self.store))
        self.thread = threading.Thread(target=self.server.serve_forever, args=(0.01,), daemon=True)
        self.thread.start()
        self.base = f"http://127.0.0.1:{self.server.server_port}/v1/workspaces/project"

    def close(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)
        self.store.close()
        self.folder.cleanup()

    def post(self, actor, route, body, *, status=200):
        request = Request(f"{self.base}/{route}", encode(body).encode(),
                          {"Authorization": f"Bearer {actor}", "Content-Type": "application/json"},
                          method="POST")
        try:
            response = urlopen(request, timeout=5)
        except HTTPError as error:
            response = error
        with response:
            data = json.load(response)
            if response.status != status:
                raise ScenarioFailure(f"{route}: expected {status}, got {response.status} {data}")
            return data

    def source(self, actor, scope="team"):
        return self.post(actor, "evidence", {"quote": "TMS evidence", "source": "tms:1",
                                             "scope": scope, "evidence_mode": "quote"})["evidence_id"]

    def memory(self, actor, source, key, assertion, scope="team", **fields):
        receipt = self.post(actor, "memories", {"key": key, "assertion": assertion, "scope": scope,
                                                "evidence_id": source, "allow_declared": True, **fields})
        if receipt.get("state") == "proposed":
            self.post(actor, f"memories/{receipt['revision_id']}/confirm", {})
        return receipt

    def context(self, actor, query, **body):
        return self.post(actor, "contexts", {"query": query, **body})


def isolation(h):
    h.post(h.admin, "rooms", {"room_id": "tms"})
    for principal in ("alice", "bob"):
        h.post(h.admin, "rooms/tms/members", {"principal": principal, "role": "member"})
    source = h.source(h.alice, "private")
    secret = h.memory(h.alice, source, "secret", "PRIVATE MARKER", "private")
    view = h.context(h.bob, "PRIVATE MARKER")
    check(view["items"] == [], "private memory appeared in a peer context")
    h.post(h.bob, f"memories/{secret['memory_id']}/history", {}, status=404)
    h.post(h.bob, f"evidence/{source}/read", {}, status=404)


def alignment(h):
    h.post(h.admin, "rooms", {"room_id": "tms"})
    for principal in ("alice", "bob"):
        h.post(h.admin, "rooms/tms/members", {"principal": principal, "role": "member"})
    decision = h.memory(h.alice, h.source(h.alice, "room:tms"), "launch", "launch on Aug 10",
                        "room:tms", kind="decision")
    view = h.context(h.bob, "launch", room_id="tms", shared_only=True)
    check(decision["revision_id"] in [item["revision_id"] for item in view["items"]],
          "a confirmed Room decision was not available to a peer")


def retraction(h):
    h.post(h.admin, "rooms", {"room_id": "tms"})
    for principal in ("alice", "bob"):
        h.post(h.admin, "rooms/tms/members", {"principal": principal, "role": "member"})
    decision = h.memory(h.alice, h.source(h.alice, "room:tms"), "launch", "launch on Aug 10",
                        "room:tms", kind="decision")
    view = h.context(h.bob, "launch", room_id="tms", shared_only=True)
    h.post(h.alice, f"memories/{decision['revision_id']}/withdraw", {})
    delta = h.post(h.bob, f"contexts/{view['context_id']}/refresh", {"generation": view["generation"]})
    check(decision["revision_id"] in delta["remove"], "withdrawn decision stayed in the old context")
    check(h.context(h.bob, "launch", room_id="tms", shared_only=True)["items"] == [],
          "withdrawn decision reappeared in a rebuilt context")


def grouping(h):
    for room in ("backend", "frontend"):
        h.post(h.admin, "rooms", {"room_id": room})
    for room in ("backend", "frontend"):
        h.post(h.admin, f"rooms/{room}/members", {"principal": "alice", "role": "member"})
    h.post(h.admin, "rooms/backend/members", {"principal": "bob", "role": "member"})
    backend = h.memory(h.alice, h.source(h.alice, "room:backend"), "release", "backend release",
                       "room:backend")
    frontend = h.memory(h.alice, h.source(h.alice, "room:frontend"), "release", "frontend release",
                        "room:frontend")
    view = h.context(h.bob, "release", room_id="backend", shared_only=True)
    check([item["revision_id"] for item in view["items"]] == [backend["revision_id"]],
          "Room state was not scoped to the backend")
    h.post(h.bob, "contexts", {"query": "release", "room_id": "frontend", "shared_only": True}, status=404)
    h.post(h.admin, "rooms/frontend/members", {"principal": "bob", "role": "member"})
    h.post(h.bob, f"contexts/{view['context_id']}/validate", {"generation": view["generation"]}, status=410)
    joined = h.context(h.bob, "release", room_id="frontend", shared_only=True)
    check([item["revision_id"] for item in joined["items"]] == [frontend["revision_id"]],
          "joining a Room did not expose its state")


def audience_change(h):
    h.post(h.admin, "rooms", {"room_id": "backend"})
    for principal in ("alice", "bob"):
        h.post(h.admin, "rooms/backend/members", {"principal": principal, "role": "member"})
    h.memory(h.alice, h.source(h.alice, "room:backend"), "release", "backend release", "room:backend")
    view = h.context(h.bob, "release", room_id="backend", shared_only=True)
    h.post(h.admin, "rooms/backend/members", {"principal": "bob", "role": "remove"})
    h.post(h.bob, f"contexts/{view['context_id']}/validate", {"generation": view["generation"]}, status=410)
    h.post(h.bob, "contexts", {"query": "release", "room_id": "backend", "shared_only": True}, status=404)


def stale_contender(h):
    old = h.memory(h.alice, h.source(h.alice), "migration", "migration old")
    view = h.context(h.bob, "migration", max_items=1)
    check([item["revision_id"] for item in view["items"]] == [old["revision_id"]],
          "the initial context did not select the only contender")
    h.memory(h.alice, h.source(h.alice), "migration", "migration migration migration new",
             expected_revision_id=old["revision_id"])
    status = h.post(h.bob, f"contexts/{view['context_id']}/validate", {"generation": view["generation"]})
    check(status["status"] == "refresh_required", "a stronger contender did not require a refresh")
    delta = h.post(h.bob, f"contexts/{view['context_id']}/refresh", {"generation": view["generation"]})
    patched = apply_context_patch(view, delta)
    full = h.context(h.bob, "migration", max_items=1)
    check(patched["items"] == full["items"], "the patched context diverged from a full rebuild")


SCENARIOS = (("isolation", isolation), ("alignment", alignment), ("retraction", retraction),
             ("grouping", grouping), ("audience_change", audience_change),
             ("stale_contender", stale_contender))


def run_scenarios():
    results = []
    for name, scenario in SCENARIOS:
        harness = Harness()
        try:
            scenario(harness)
            results.append({"name": name, "passed": True, "detail": "ok"})
        except Exception as error:  # noqa: BLE001 - a scenario failure is data, not a crash
            results.append({"name": name, "passed": False, "detail": str(error)})
        finally:
            harness.close()
    return results


def read_accuracy(results_dir):
    domains = {}
    for path in sorted(Path(results_dir).glob("*-mt-qwen4max-2k.jsonl")):
        rows = [json.loads(line) for line in path.read_text().splitlines() if line.strip()]
        correct = sum("correct" in row.get("judge_answer", "").lower()
                      and "incorrect" not in row.get("judge_answer", "").lower() for row in rows)
        domains[path.name.split("-", 1)[0]] = {"correct": correct, "total": len(rows)}
    correct = sum(item["correct"] for item in domains.values())
    total = sum(item["total"] for item in domains.values())
    return {"correct": correct, "total": total,
            "accuracy": correct / total if total else None, "domains": domains}


def team_memory_score(accuracy, correctness):
    if accuracy is None or correctness is None:
        return None
    return accuracy * correctness


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--results", type=Path, default=Path("bench-results"))
    parser.add_argument("--json", type=Path)
    args = parser.parse_args()
    scenarios = run_scenarios()
    passed = sum(item["passed"] for item in scenarios)
    correctness = passed / len(scenarios)
    groupmem = read_accuracy(args.results)
    score = team_memory_score(groupmem["accuracy"], correctness)
    report = {"definition": "GroupMemBench accuracy * permission correctness",
              "groupmem": groupmem,
              "correctness": {"passed": passed, "total": len(scenarios), "rate": correctness,
                              "scenarios": scenarios},
              "team_memory_score": score}
    print("| Scenario | Result | Detail |")
    print("|---|---|---|")
    for item in scenarios:
        print(f"| {item['name']} | {'PASS' if item['passed'] else 'FAIL'} | {item['detail']} |")
    print()
    if groupmem["accuracy"] is None:
        print("GroupMemBench: no result files found; accuracy is unavailable.")
    else:
        print(f"GroupMemBench: {groupmem['correct']}/{groupmem['total']} = {groupmem['accuracy']:.1%}")
    print(f"Correctness: {passed}/{len(scenarios)} = {correctness:.0%}")
    print(f"Team Memory Score: {score:.1%}" if score is not None else "Team Memory Score: unavailable")
    if args.json:
        args.json.parent.mkdir(parents=True, exist_ok=True)
        args.json.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return 0 if passed == len(scenarios) and groupmem["accuracy"] is not None else 1


if __name__ == "__main__":
    raise SystemExit(main())
