"""Runnable example against a fresh demo workspace."""

import json
import os
from urllib.request import Request, urlopen


BASE = os.environ.get("TEAM_URL", "http://127.0.0.1:8770") + "/v1/workspaces/demo"


def post(token, route, body):
    request = Request(
        f"{BASE}/{route}",
        data=json.dumps(body).encode(),
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
        method="POST",
    )
    with urlopen(request, timeout=10) as response:
        return json.load(response)


def main():
    alice = os.environ["ALICE_TOKEN"]
    bob = os.environ["BOB_TOKEN"]
    source = post(alice, "evidence", {
        "scope": "team", "quote": "Migration supported on PostgreSQL and SQLite.",
        "source": "demo:compatibility-notes",
    })
    first = post(alice, "memories", {
        "scope": "team", "key": "database", "assertion": "Migration is supported.",
        **source,
    })
    view = post(bob, "contexts", {"query": "PostgreSQL migration"})
    route = f"contexts/{view['context_id']}"
    new = post(alice, "memories", {
        "scope": "team", "key": "test-run", "assertion": "PostgreSQL migration passed.",
        **source,
    })
    base = {"generation": view["generation"]}
    status = post(bob, route + "/validate", base)
    delta = post(bob, route + "/refresh", base)
    assert status["status"] == "refresh_required"
    assert delta["order"] == [new["revision_id"], first["revision_id"]]
    post(alice, f"evidence/{source['evidence_id']}/withdraw", {})
    withdrawal = post(bob, route + "/refresh", {"generation": delta["generation"]})
    assert len(withdrawal["remove"]) == 2 and not withdrawal["order"]
    print("Published from Alice, refreshed by Bob, and removed after withdrawal.")


if __name__ == "__main__":
    main()
