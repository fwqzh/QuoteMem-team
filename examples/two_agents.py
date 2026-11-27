"""Share confirmed memory snapshots between independently credentialed people."""

import os
import tempfile
import threading
from http.server import ThreadingHTTPServer

from quotemem_team import rooms
from quotemem_team.__main__ import handler
from quotemem_team.client import WorkspaceClient, apply_context_patch
from quotemem_team.store import Store


def share(alice, bob):
    alice_id = alice.post("identity", {})["principal"]
    bob_id = bob.post("identity", {})["principal"]
    assert alice_id != bob_id
    room = next(item["room_id"] for item in alice.post("rooms/list", {})["items"]
                if item["name"] == "team" and item["kind"] == "team")
    assert room in {item["room_id"] for item in bob.post("rooms/list", {})["items"]}

    private = alice.post("evidence", {"quote": "Private review notes", "source": "demo:compatibility"})
    original = alice.post("memories", {"key": "notes", "assertion": "migration supported", **private})
    first = alice.post("publications", {"room_id": room, "key": "database", "kind": "decision",
                                       "source_revision_id": original["revision_id"]})
    view = bob.post("contexts", {"query": "PostgreSQL migration"})
    assert not view["items"]
    route = f"contexts/{view['context_id']}"
    alice.post(f"publications/versions/{first['version_id']}/confirm", {})
    view = apply_context_patch(view, bob.post(route + "/refresh", {"generation": 1}))
    assert [item["revision_id"] for item in view["items"]] == [first["version_id"]]
    assert "quote" not in view["items"][0]
    print(f"{bob_id} received {alice_id}'s confirmed decision and its source reference.")

    unrelated = bob.post("contexts", {"query": "billing"})
    new = bob.post("publications", {"room_id": room, "key": "test-run", "source": "demo:test-output",
                                   "assertion": "PostgreSQL migration passed.", "depends_on": [first["version_id"]]})
    bob.post(f"publications/versions/{new['version_id']}/confirm", {})
    base = {"generation": view["generation"]}
    assert bob.post(route + "/validate", base)["status"] == "refresh_required"
    assert bob.post(f"contexts/{unrelated['context_id']}/validate",
                    {"generation": unrelated["generation"]})["status"] == "valid"
    view = apply_context_patch(view, bob.post(route + "/refresh", base))
    assert [item["revision_id"] for item in view["items"]] == [new["version_id"], first["version_id"]]
    print("The new observation refreshed the migration view. The billing view stayed valid.")

    alice.post(f"publications/{first['publication_id']}/withdraw", {})
    patch = bob.post(route + "/refresh", {"generation": view["generation"]})
    assert len(patch["remove"]) == 2 and apply_context_patch(view, patch)["items"] == []
    assert alice.post(f"memories/{original['memory_id']}/history", {})["versions"]
    print("Withdrawal removed both room versions. The private original is still available to its owner.")


def main():
    alice, bob = os.getenv("ALICE_TOKEN"), os.getenv("BOB_TOKEN")
    if alice or bob or os.getenv("TEAM_URL"):
        if not alice or not bob:
            raise SystemExit("Set both ALICE_TOKEN and BOB_TOKEN for an existing demo workspace")
        url = os.getenv("TEAM_URL", "http://127.0.0.1:8770")
        space, ca = os.getenv("TEAM_WORKSPACE", "demo"), os.getenv("TEAM_CA_FILE")
        share(WorkspaceClient(url, space, alice, ca), WorkspaceClient(url, space, bob, ca))
        return

    with tempfile.TemporaryDirectory(prefix="quotemem-team-demo-") as directory:
        store = Store(directory + "/team.sqlite3")
        alice = store.member("demo", "alice", "member")
        bob = store.member("demo", "bob", "member")
        with store.transaction(write=True) as db:
            actor = store.authenticate(db, "demo", f"Bearer {alice}")
            room = rooms.list_rooms(db, actor)["items"][0]["room_id"]
            rooms.set_room_member(db, actor, room, "bob", "member")
        with ThreadingHTTPServer(("127.0.0.1", 0), handler(store)) as server:
            thread = threading.Thread(target=server.serve_forever, args=(0.05,), daemon=True)
            thread.start()
            url = f"http://127.0.0.1:{server.server_port}"
            try:
                share(WorkspaceClient(url, "demo", alice), WorkspaceClient(url, "demo", bob))
            finally:
                server.shutdown()
                thread.join()


if __name__ == "__main__":
    main()
