"""Compare two commit orders with global-clock and write-key-only controls."""

import json
import tempfile

from quotemem_team import journal, workspace
from quotemem_team.store import Problem, Store


def members(space):
    return [{"workspace": space, "principal": name, "role": "member"}
            for name in ("alice", "bob")]


def active_task(db, actor, title):
    task = workspace.create_task(db, actor, {"title": title})
    return workspace.claim(db, actor, task["id"], {"expected_generation": task["generation"]})


def artifact(name, character, expected=None):
    reference = {"name": name, "locator": f"urn:sha256:{character * 64}", "sha256": character * 64}
    if expected is not None:
        reference["expected_revision_id"] = expected
    return reference


def run_case(store, strategy, scenario):
    space = f"{strategy}-{scenario}"
    alice, bob = members(space)
    for actor in (alice, bob):
        store.member(space, actor["principal"], actor["role"])
    with store.transaction(write=True) as db:
        a = active_task(db, alice, "Publish dataset")
        b = active_task(db, bob, "Publish report")
        base = None
        if scenario != "independent":
            initial = workspace.contribution(db, alice, a["id"], {
                "expected_generation": a["generation"], "artifacts": [artifact("data", "a")],
            }, store)
            a = initial["task"]
            base = initial["artifacts"][0]["revision_id"]
        observed = journal.watermark(db, space)

    a_write = {"expected_generation": a["generation"], "complete": True,
               "artifacts": [artifact("data", "b", base)]}
    b_write = {"expected_generation": b["generation"], "complete": True,
               "artifacts": [artifact("report", "c")]}
    if base is not None and strategy != "write-key-only":
        b_write["requires_artifacts"] = [{"task_id": a["id"], "name": "data", "revision_id": base}]
    actions = [(alice, a["id"], a_write), (bob, b["id"], b_write)]
    if scenario == "report-first":
        actions.reverse()

    successes = 0
    errors = []
    for actor, task, request in actions:
        try:
            with store.transaction(write=True) as db:
                if strategy == "workspace-clock" and journal.watermark(db, space) != observed:
                    raise Problem(409, "workspace_changed")
                workspace.contribution(db, actor, task, request, store)
            successes += 1
        except Problem as error:
            assert error.status == 409, error.code
            errors.append(error.code)
    with store.transaction() as db:
        report = workspace.head(db, space, b["id"], "report")
        data = workspace.head(db, space, a["id"], "data")
    return {"committed": successes, "conflicts": errors,
            "stale_report_visible": base is not None and report is not None and data != base}


def main():
    strategies = ("dependency-aware", "workspace-clock", "write-key-only")
    scenarios = ("independent", "report-first", "data-first")
    with tempfile.TemporaryDirectory() as directory:
        store = Store(directory + "/team-authority")
        runs = {strategy: {scenario: run_case(store, strategy, scenario) for scenario in scenarios}
                for strategy in strategies}
    actual = runs["dependency-aware"]
    assert actual["independent"]["committed"] == 2
    assert actual["report-first"]["conflicts"] == ["artifact_revalidation_required"]
    assert actual["data-first"]["conflicts"] == ["artifact_dependency_changed"]
    assert not any(result["stale_report_visible"] for result in actual.values())
    assert runs["workspace-clock"]["independent"]["committed"] == 1
    assert all(runs["write-key-only"][scenario]["stale_report_visible"] for scenario in scenarios[1:])
    print(json.dumps(runs, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
