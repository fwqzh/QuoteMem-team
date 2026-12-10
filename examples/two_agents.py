"""Run a handoff using two independent credentials and an ephemeral workspace."""

import argparse
import os
import tempfile
import threading
from contextlib import closing
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from quotemem_team import receipts
from quotemem_team.__main__ import handler
from quotemem_team.client import WorkspaceClient, apply_context_patch
from quotemem_team.mcp import Bridge
from quotemem_team.store import Store


def handoff(alice, bob):
    alice_id = alice.post("identity", {})["principal"]
    bob_id = bob.post("identity", {})["principal"]
    assert alice_id != bob_id
    task = alice.post("tasks", {"title": "Review migration", "labels": ["demo-review"]})
    queue = bob.post("tasks/list", {"label": "demo-review"})
    assert task["id"] in {item["id"] for item in queue["items"]}
    task = bob.post(f"tasks/{task['id']}/claim", {"expected_generation": task["generation"]})
    print(f"{alice_id} created a task and {bob_id} claimed it through the shared workspace.")

    source = alice.post("evidence", {
        "scope": "team", "quote": "Migration supported on PostgreSQL and SQLite.",
        "source": "demo:compatibility-notes",
    })
    first = alice.post("memories", {
        "scope": "team", "key": "database", "assertion": "Migration is supported.",
        **source, "allow_declared": True,
    })
    alice.post(f"memories/{first['revision_id']}/confirm", {})
    private = alice.post("evidence", {"quote": "Unshared notes on the migration", "source": "demo:notes"})
    alice.post("memories", {"key": "notes", "assertion": "PostgreSQL migration private notes", **private})
    view = bob.post("contexts", {"query": "PostgreSQL migration"})
    assert [item["revision_id"] for item in view["items"]] == [first["revision_id"]]
    print(f"{bob_id} received the shared compatibility note. The private note stayed with {alice_id}.")

    route = f"contexts/{view['context_id']}"
    unrelated = bob.post("contexts", {"query": "billing"})
    result = alice.post("evidence", {"scope": "team", "quote": "PostgreSQL migration passed.",
                                    "source": "demo:test-output"})
    new = alice.post("memories", {
        "scope": "team", "key": "test-run", "assertion": "PostgreSQL migration passed.",
        **result, "allow_declared": True, "depends_on": [first["revision_id"]],
    })
    alice.post(f"memories/{new['revision_id']}/confirm", {})
    base = {"generation": view["generation"]}
    status = bob.post(route + "/validate", base)
    assert status["status"] == "refresh_required"
    assert bob.post(f"contexts/{unrelated['context_id']}/validate",
                    {"generation": unrelated["generation"]})["status"] == "valid"
    refreshed = apply_context_patch(view, bob.post(route + "/refresh", base))
    assert [item["revision_id"] for item in refreshed["items"]] == [new["revision_id"], first["revision_id"]]
    print(f"The new test result refreshed {bob_id}'s migration view. The billing view stayed valid.")

    alice.post(f"evidence/{source['evidence_id']}/withdraw", {})
    withdrawal = bob.post(route + "/refresh", {"generation": refreshed["generation"]})
    assert len(withdrawal["remove"]) == 2
    assert apply_context_patch(refreshed, withdrawal)["items"] == []
    task = bob.post(f"tasks/{task['id']}/contribute",
                    {"expected_generation": task["generation"], "complete": True})["task"]
    assert task["state"] == "done"
    print(f"Source withdrawal removed both linked notes. {bob_id} completed the task.")


def incident_handoff(commander, database, on_call, outsider, public_key):
    room, key = "payments-incident", "rollout-decision"
    commander.post("rooms", {"room_id": room})
    for principal in ("dba", "on-call"):
        commander.post(f"rooms/{room}/members", {"principal": principal, "role": "member"})
    private = database.post("evidence", {
        "source": "demo:private-dba-note", "quote": "Unverified migration theory.",
    })
    private_read = on_call.call({"name": "evidence_read", "arguments": private})
    assert private_read["isError"] and private_read["structuredContent"]["error"] == "not_found"

    def evidence(client, source, quote):
        return client.post("evidence", {"scope": f"room:{room}", "source": source,
                                        "quote": quote, "evidence_mode": "quote"})["evidence_id"]

    def propose(assertion, evidence_id, **version):
        revision = commander.post("memories", {
            "scope": f"room:{room}", "key": key, "kind": "decision",
            "evidence_id": evidence_id, "assertion": assertion,
            "allow_declared": True, **version,
        })
        return revision["revision_id"]

    request = {"name": "memory_state", "arguments": {"room_id": room, "key": key}}

    def state():
        result = on_call.call(request)
        assert not result["isError"], result
        states = result["structuredContent"]["states"]
        return states[0] if states else {"current": None}

    rollback = "Roll back the payments rollout."
    first_source = evidence(commander, "demo:incident-log", rollback)
    first = propose(rollback, first_source)
    assert state()["current"] is None
    commander.post(f"memories/{first}/confirm", {})
    current = state()["current"]
    assert (current["revision_id"], current["author"], current["evidence"]["quote"]) == (
        first, "commander", rollback)
    assert current["evidence"]["source"] == "demo:incident-log"
    print("Incident commander confirmed: roll back the payments rollout.")

    update = "The migration may already have applied. Its status is unverified."
    source = evidence(database, "demo:dba-update", update)
    hold = "Hold the payments rollout at 5% until the DBA confirms migration status."
    second = propose(hold, source, expected_revision_id=first)
    assert state()["current"]["revision_id"] == first
    commander.post(f"memories/{second}/confirm", {})
    updated = state()
    assert updated["current"]["revision_id"] == second
    assert updated["current"]["assertion"] == hold
    assert updated["current"]["evidence"]["quote"] == update
    assert updated["current"]["evidence"]["source"] == "demo:dba-update"
    previous = next(item for item in updated["history"] if item["revision_id"] == first)
    assert previous["valid_to_seq"] == updated["current"]["valid_from_seq"]
    context = on_call.post("contexts", {"room_id": room, "query": "payments rollout", "shared_only": True})
    assert [item["revision_id"] for item in context["items"]] == [second]
    denied = outsider.call(request)
    assert denied["isError"] and denied["structuredContent"]["error"] == "not_found"
    print(f"Next shift read the active decision through MCP: {hold}")
    print(f"DBA's shared update: {update}")
    print("Rollback moved to history. The DBA's private note and the Room are access-controlled.")

    result = database.post(f"evidence/{source}/withdraw", {})
    receipt = database.post(f"receipts/{result['receipt_id']}/read", {})
    proof = receipts.verify(receipt, public_key)
    assert proof["verified"] and proof["terminal"] and proof["stage"] == "local_retracted", proof
    assert receipt["segments"][0]["recipient_count"] == 1
    delta = on_call.post(f"contexts/{context['context_id']}/refresh", {"generation": context["generation"]})
    assert delta["remove"] == [second] and apply_context_patch(context, delta)["items"] == []
    withdrawn = state()
    assert withdrawn["current"] is None
    assert any(item["revision_id"] == first for item in withdrawn["history"])
    print("The DBA withdrew the source. Current decision: unavailable. The old rollback stayed in history.")
    print("The local withdrawal receipt verified offline and records one prior recipient.")


def local_demo(incident):
    with tempfile.TemporaryDirectory(prefix="quotemem-team-demo-") as directory, \
            closing(Store(Path(directory) / "team-authority")) as store:
        if incident:
            commander = store.member("demo", "commander", "admin")
            database = store.member("demo", "dba", "member")
            store.member("demo", "on-call", "member")
            on_call = store.issue_credential("demo", "on-call", "agent", "mcp")
            outsider = store.member("demo", "outsider", "member")
            private_key = Path(directory) / "receipt-private.pem"
            public_key = Path(directory) / "receipt-public.pem"
            receipts.keygen(private_key, public_key)
        else:
            alice = store.member("demo", "alice", "member")
            bob = store.member("demo", "bob", "reviewer")
        with ThreadingHTTPServer(("127.0.0.1", 0), handler(store)) as server:
            thread = threading.Thread(target=server.serve_forever, args=(0.05,), daemon=True)
            thread.start()
            url = f"http://127.0.0.1:{server.server_port}"
            try:
                if incident:
                    with patch.dict(os.environ, {"TEAM_RECEIPT_SIGNING_KEY": str(private_key)}):
                        incident_handoff(WorkspaceClient(url, "demo", commander),
                                         WorkspaceClient(url, "demo", database),
                                         Bridge(url, "demo", on_call), Bridge(url, "demo", outsider),
                                         public_key.read_bytes())
                else:
                    handoff(WorkspaceClient(url, "demo", alice), WorkspaceClient(url, "demo", bob))
            finally:
                server.shutdown()
                thread.join()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--incident-handoff", action="store_true",
                        help="Replay a payments incident handoff and verify a local withdrawal receipt.")
    if parser.parse_args().incident_handoff:
        local_demo(incident=True)
        return

    alice, bob = os.getenv("ALICE_TOKEN"), os.getenv("BOB_TOKEN")
    if alice or bob or os.getenv("TEAM_URL"):
        if not alice or not bob:
            raise SystemExit("Set both ALICE_TOKEN and BOB_TOKEN for an existing demo workspace")
        url = os.getenv("TEAM_URL", "http://127.0.0.1:8770")
        space, ca = os.getenv("TEAM_WORKSPACE", "demo"), os.getenv("TEAM_CA_FILE")
        handoff(WorkspaceClient(url, space, alice, ca), WorkspaceClient(url, space, bob, ca))
    else:
        local_demo(incident=False)


if __name__ == "__main__":
    main()
