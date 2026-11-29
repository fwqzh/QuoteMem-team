"""Run a handoff using two independent credentials and an ephemeral workspace."""

import os
import tempfile
import threading
from http.server import ThreadingHTTPServer

from quotemem_team.__main__ import handler
from quotemem_team.client import WorkspaceClient, apply_context_patch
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


def main():
    alice, bob = os.getenv("ALICE_TOKEN"), os.getenv("BOB_TOKEN")
    if alice or bob or os.getenv("TEAM_URL"):
        if not alice or not bob:
            raise SystemExit("Set both ALICE_TOKEN and BOB_TOKEN for an existing demo workspace")
        url = os.getenv("TEAM_URL", "http://127.0.0.1:8770")
        space, ca = os.getenv("TEAM_WORKSPACE", "demo"), os.getenv("TEAM_CA_FILE")
        handoff(WorkspaceClient(url, space, alice, ca), WorkspaceClient(url, space, bob, ca))
        return

    with tempfile.TemporaryDirectory(prefix="quotemem-team-demo-") as directory:
        store = Store(directory + "/team-authority")
        alice = store.member("demo", "alice", "member")
        bob = store.member("demo", "bob", "reviewer")
        with ThreadingHTTPServer(("127.0.0.1", 0), handler(store)) as server:
            thread = threading.Thread(target=server.serve_forever, args=(0.05,), daemon=True)
            thread.start()
            url = f"http://127.0.0.1:{server.server_port}"
            try:
                handoff(WorkspaceClient(url, "demo", alice), WorkspaceClient(url, "demo", bob))
            finally:
                server.shutdown()
                thread.join()


if __name__ == "__main__":
    main()
