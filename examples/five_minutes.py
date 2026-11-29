"""Exercise scoped recall with five independently provisioned clients."""

import json
import os
import subprocess
import sys
import tempfile
import threading
from http.server import ThreadingHTTPServer
from urllib.error import HTTPError

from quotemem_team.__main__ import handler
from quotemem_team.client import WorkspaceClient, apply_context_patch
from quotemem_team.store import Store


def not_found(client, route):
    try:
        client.post(route, {})
    except HTTPError as error:
        with error:
            return error.code, json.load(error)
    raise AssertionError(f"Inaccessible route returned a result: {route}")


def check_scope(alice, bob, outsider, scope):
    selector = {"query": "migration readiness"}
    missing = "0" * 32
    empty = outsider.post("contexts", selector)
    proof = alice.post("evidence", {"scope": scope, "quote": "Ready for migration", "source": "demo:decision",
                                    "evidence_mode": "quote"})
    decision = alice.post("memories", {**proof, "scope": scope, "key": "migration",
                                      "assertion": "migration ready", "kind": "decision", "allow_declared": True})
    assert decision["state"] == "proposed" and not bob.post("contexts", selector)["items"]
    alice.post(f"memories/{decision['revision_id']}/confirm", {})
    source = alice.post("evidence", {"scope": scope, "quote": "Readiness checked", "source": "demo:review"})
    derived = alice.post("memories", {**source, "scope": scope, "key": "readiness",
                                     "assertion": "migration readiness confirmed", "allow_declared": True,
                                     "depends_on": [decision["revision_id"]]})
    alice.post(f"memories/{derived['revision_id']}/confirm", {})
    view = bob.post("contexts", selector)
    expected = {decision["revision_id"], derived["revision_id"]}
    assert {item["revision_id"] for item in view["items"]} == expected
    assert bob.post(f"evidence/{proof['evidence_id']}/read", {})["source"] == "demo:decision"
    print("1. The selected audience received the shared memory and could read its source.")

    outside = outsider.post(f"contexts/{empty['context_id']}/refresh", {"generation": empty["generation"]})
    assert outside["generation"] == empty["generation"] and not outside["order"]
    assert not_found(outsider, f"memories/{decision['memory_id']}/history") == not_found(
        outsider, f"memories/{missing}/history") == (404, {"error": "not_found"})
    assert not_found(outsider, f"evidence/{proof['evidence_id']}/read") == not_found(
        outsider, f"evidence/{missing}/read") == (404, {"error": "not_found"})
    print("2. The outsider received the same response for unavailable and nonexistent records.")

    route = f"contexts/{view['context_id']}/refresh"
    alice.post(f"memories/{decision['revision_id']}/withdraw", {})
    patch = bob.post(route, {"generation": view["generation"]})
    assert set(patch["remove"]) == expected
    view = apply_context_patch(view, patch)
    assert not view["items"]
    print("3. Withdrawal removed the source-backed memory and its derived version.")

    private = alice.post("evidence", {"quote": "PRIVATE MARKER", "source": "demo:private"})
    personal = alice.post("memories", {**private, "key": "migration-private", "assertion": "migration PRIVATE MARKER"})
    patch = bob.post(route, {"generation": view["generation"]})
    assert patch["generation"] == view["generation"] and not patch["order"] and not patch["upsert"]
    assert not_found(bob, f"memories/{personal['memory_id']}/history") == not_found(
        bob, f"memories/{missing}/history")
    assert not_found(bob, f"evidence/{private['evidence_id']}/read") == not_found(bob, f"evidence/{missing}/read")
    print("4. A private write changed neither the recipient's items nor its visible generation.")


def main():
    with tempfile.TemporaryDirectory(prefix="quotemem-five-minutes-") as directory:
        db = f"{directory}/team-authority"
        with ThreadingHTTPServer(("127.0.0.1", 0), handler(Store(db))) as server:
            thread = threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True)
            thread.start()
            try:
                url = f"http://127.0.0.1:{server.server_port}"
                members = "alice:admin bob:member carol:member dana:member eve:member".split()
                joined = subprocess.check_output([sys.executable, "-m", "quotemem_team", "--data-dir", db, "join",
                                                  "demo", "--url", url, "--members", *members], text=True, timeout=10)
                clients = {}
                for line in joined.splitlines():
                    entry = json.loads(line)
                    env = entry["mcp_config"]["env"]
                    request = [
                        {"id": 1, "method": "initialize", "params": {"protocolVersion": "2025-11-25"}},
                        {"method": "notifications/initialized"},
                        {"id": 2, "method": "tools/call", "params": {"name": "workspace_identity", "arguments": {}}},
                    ]
                    bridge = subprocess.check_output(
                        [sys.executable, "-m", "quotemem_team.mcp"], env={**os.environ, **env}, text=True, timeout=10,
                        input="".join(json.dumps({"jsonrpc": "2.0", **item}) + "\n" for item in request),
                    )
                    identity = json.loads(bridge.splitlines()[-1])["result"]["structuredContent"]
                    assert identity == {"workspace": "demo", "principal": entry["principal"], "role": entry["role"]}
                    clients[identity["principal"]] = WorkspaceClient(url, "demo", entry["token"])
                assert len(clients) == 5
                print("Five independently configured MCP bridges authenticated.")
                alice, bob, outsider = (clients[name] for name in ("alice", "bob", "carol"))
                alice.post("rooms", {"room_id": "backend"})
                alice.post("rooms/backend/members", {"principal": "bob", "role": "member"})
                check_scope(alice, bob, outsider, "room:backend")
            finally:
                server.shutdown()
                thread.join()


if __name__ == "__main__":
    main()
