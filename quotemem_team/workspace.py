"""Workspace tasks, immutable artifact references, and atomic contributions."""

import re
import time
from uuid import uuid4

from . import verification
from .store import Problem, text
from .visibility import BLOCKED_TASKS


SCHEMA = """
CREATE TABLE IF NOT EXISTS tasks(
    workspace TEXT NOT NULL, id TEXT NOT NULL, title TEXT NOT NULL,
    generation INTEGER NOT NULL, assignee TEXT, state TEXT NOT NULL,
    PRIMARY KEY(workspace,id)
);
CREATE TABLE IF NOT EXISTS task_leases(
    workspace TEXT NOT NULL, task_id TEXT NOT NULL, expires_at REAL NOT NULL,
    PRIMARY KEY(workspace,task_id)
);
CREATE TABLE IF NOT EXISTS task_dependencies(
    workspace TEXT NOT NULL, task_id TEXT NOT NULL, prerequisite TEXT NOT NULL,
    PRIMARY KEY(workspace,task_id,prerequisite)
);
CREATE INDEX IF NOT EXISTS task_dependencies_prereq ON task_dependencies(workspace,prerequisite);
CREATE TABLE IF NOT EXISTS problem_proposals(
    workspace TEXT NOT NULL, id TEXT NOT NULL, title TEXT NOT NULL,
    author TEXT NOT NULL, evidence_id TEXT NOT NULL REFERENCES evidence(id), task_id TEXT,
    PRIMARY KEY(workspace,id)
);
CREATE INDEX IF NOT EXISTS proposal_task ON problem_proposals(workspace,task_id);
CREATE TABLE IF NOT EXISTS artifact_versions(
    workspace TEXT NOT NULL, id TEXT NOT NULL, task_id TEXT NOT NULL,
    name TEXT NOT NULL, locator TEXT NOT NULL, sha256 TEXT NOT NULL,
    PRIMARY KEY(workspace,id)
);
CREATE TABLE IF NOT EXISTS artifact_heads(
    workspace TEXT NOT NULL, task_id TEXT NOT NULL, name TEXT NOT NULL, version TEXT NOT NULL,
    PRIMARY KEY(workspace,task_id,name)
);
CREATE TABLE IF NOT EXISTS artifact_dependencies(
    workspace TEXT NOT NULL, version TEXT NOT NULL,
    task_id TEXT NOT NULL, name TEXT NOT NULL, required_version TEXT NOT NULL,
    PRIMARY KEY(workspace,version,task_id,name)
);
CREATE INDEX IF NOT EXISTS artifact_dependencies_task ON artifact_dependencies(workspace,task_id,name);
CREATE TABLE IF NOT EXISTS context_tasks(
    id TEXT PRIMARY KEY REFERENCES contexts(id) ON DELETE CASCADE, task_id TEXT NOT NULL
);
"""


def get_task(db, actor, task_id):
    task = db.execute(
        BLOCKED_TASKS +
        "SELECT id,title,generation,assignee,state FROM tasks WHERE workspace=:workspace AND id=:id "
        "AND id NOT IN (SELECT id FROM blocked_tasks)",
        {"workspace": actor["workspace"], "id": task_id},
    ).fetchone()
    if task is None:
        raise Problem(404, "not_found")
    result = {**dict(task), "requires_tasks": [row[0] for row in db.execute(
        "SELECT prerequisite FROM task_dependencies WHERE workspace=? AND task_id=? ORDER BY prerequisite",
        (actor["workspace"], task_id),
    )]}
    labels = [row[0] for row in db.execute(
        "SELECT label FROM task_labels WHERE workspace=? AND task_id=? ORDER BY label",
        (actor["workspace"], task_id),
    )]
    if labels:
        result["labels"] = labels
    return result


def task_labels(value):
    if not isinstance(value, list) or len(value) > 16:
        raise Problem(422, "invalid_task_labels")
    return sorted({text(label, 64) for label in value})


def list_tasks(db, actor, body):
    state = body.get("state", "open")
    if state not in ("open", "active", "done", "needs_review", "all"):
        raise Problem(422, "invalid_task_state")
    limit = body.get("limit", 25)
    if type(limit) is not int or not 1 <= limit <= 100:
        raise Problem(422, "invalid_page_size")
    after = body.get("after", "")
    if "after" in body:
        if not isinstance(after, str) or len(after) != 32 or any(c not in "0123456789abcdef" for c in after):
            raise Problem(422, "invalid_task_cursor")
    label = text(body["label"], 64) if "label" in body else None
    rows = db.execute(
        BLOCKED_TASKS +
        "SELECT t.id,t.title,t.generation,t.assignee,t.state FROM tasks t WHERE t.workspace=:workspace "
        "AND (:state='all' OR state=:state) AND id>:after AND id NOT IN (SELECT id FROM blocked_tasks) "
        "AND (:label IS NULL OR EXISTS (SELECT 1 FROM task_labels l WHERE l.workspace=t.workspace "
        "AND l.task_id=t.id AND l.label=:label)) "
        "ORDER BY id LIMIT :limit",
        {"workspace": actor["workspace"], "state": state, "after": after, "label": label, "limit": limit + 1},
    ).fetchall()
    return {"items": [dict(row) for row in rows[:limit]],
            "next_after": rows[limit - 1]["id"] if len(rows) > limit else None}


def create_task(db, actor, body):
    title = text(body.get("title"), 300)
    labels = task_labels(body.get("labels", []))
    dependencies = body.get("requires_tasks", [])
    if not isinstance(dependencies, list) or len(dependencies) > 32:
        raise Problem(422, "invalid_task_dependencies")
    dependencies = {text(dependency, 64) for dependency in dependencies}
    for dependency in dependencies:
        get_task(db, actor, dependency)
    task_id = uuid4().hex
    db.execute(
        "INSERT INTO tasks VALUES (?,?,?,1,NULL,'open')",
        (actor["workspace"], task_id, title),
    )
    db.executemany(
        "INSERT INTO task_dependencies VALUES (?,?,?)",
        [(actor["workspace"], task_id, dependency) for dependency in sorted(dependencies)],
    )
    db.executemany(
        "INSERT INTO task_labels VALUES (?,?,?)",
        [(actor["workspace"], task_id, label) for label in labels],
    )
    return get_task(db, actor, task_id)


def propose(db, actor, body, store):
    title = text(body.get("title"), 300)
    evidence = store.read_evidence(db, actor, text(body.get("evidence_id"), 64))
    if evidence["scope"] != "team":
        raise Problem(422, "private_evidence")
    ref = uuid4().hex
    db.execute(
        "INSERT INTO problem_proposals VALUES (?,?,?,?,?,NULL)",
        (actor["workspace"], ref, title, actor["principal"], evidence["evidence_id"]),
    )
    return {"proposal_id": ref}


def visible_proposal(db, actor, ref):
    proposal = db.execute(
        "SELECT p.* FROM problem_proposals p JOIN evidence e ON e.id=p.evidence_id "
        "WHERE p.workspace=? AND p.id=? AND e.scope='team' AND e.withdrawn=0",
        (actor["workspace"], ref),
    ).fetchone()
    if not proposal:
        raise Problem(404, "not_found")
    return proposal


def adopt(db, actor, ref):
    if actor["role"] != "admin":
        raise Problem(403, "adoption_denied")
    proposal = visible_proposal(db, actor, ref)
    if proposal["task_id"]:
        return get_task(db, actor, proposal["task_id"])
    task = create_task(db, actor, {"title": proposal["title"]})
    db.execute(
        "UPDATE problem_proposals SET task_id=? WHERE workspace=? AND id=?",
        (task["id"], actor["workspace"], ref),
    )
    return task


def expect_generation(task, body):
    generation = body.get("expected_generation")
    if type(generation) is not int or generation != task["generation"]:
        raise Problem(409, "task_conflict")


def get_lease(db, actor, task_id):
    return db.execute(
        "SELECT expires_at FROM task_leases WHERE workspace=? AND task_id=?",
        (actor["workspace"], task_id),
    ).fetchone()


def lease_length(body, *, optional):
    seconds = body.get("lease_seconds")
    if seconds is None and optional:
        return None
    if type(seconds) is not int or not 1 <= seconds <= 3600:
        raise Problem(422, "invalid_lease")
    return seconds


def claim(db, actor, task_id, body):
    task = get_task(db, actor, task_id)
    expect_generation(task, body)
    assignee = body.get("assignee", actor["principal"])
    prev_lease = get_lease(db, actor, task_id)
    now = time.time()
    expired = prev_lease is not None and prev_lease["expires_at"] <= now
    claimable = task["state"] == "open" or (task["state"] == "active" and expired)
    if actor["role"] != "admin" and (not claimable or assignee != actor["principal"]):
        raise Problem(403, "assignment_denied")
    if task["state"] == "done":
        raise Problem(409, "task_closed")
    assignee = text(assignee, 120)
    member = db.execute(
        "SELECT 1 FROM members WHERE workspace=? AND principal=? AND token_hash IS NOT NULL",
        (actor["workspace"], assignee),
    ).fetchone()
    if not member:
        raise Problem(404, "not_found")
    db.execute(
        "UPDATE tasks SET assignee=?,state='active',generation=generation+1 WHERE workspace=? AND id=?",
        (assignee, actor["workspace"], task_id),
    )
    length = lease_length(body, optional=True)
    params = (actor["workspace"], task_id)
    task = get_task(db, actor, task_id)
    if length is None:
        db.execute("DELETE FROM task_leases WHERE workspace=? AND task_id=?", params)
        return task
    expires = now + length
    db.execute("INSERT INTO task_leases VALUES (?,?,?) "
               "ON CONFLICT(workspace,task_id) DO UPDATE SET expires_at=excluded.expires_at",
               (*params, expires))
    return {**task, "lease_until": expires}


def renew(db, actor, task_id, body):
    task = get_task(db, actor, task_id)
    expect_generation(task, body)
    lease = get_lease(db, actor, task_id)
    now = time.time()
    if (task["state"] != "active" or task["assignee"] != actor["principal"]
        or lease is None or lease["expires_at"] <= now):
        raise Problem(409, "lease_not_held")
    expires = now + lease_length(body, optional=False)
    db.execute("UPDATE task_leases SET expires_at=? WHERE workspace=? AND task_id=?",
               (expires, actor["workspace"], task_id))
    return {"task_id": task_id, "generation": task["generation"], "lease_until": expires}


def artifacts(db, actor, task_id):
    get_task(db, actor, task_id)
    return [dict(row) for row in db.execute(
        "SELECT v.id AS revision_id,v.name,v.locator,v.sha256 FROM artifact_heads h "
        "JOIN artifact_versions v ON v.workspace=h.workspace AND v.id=h.version "
        "WHERE h.workspace=? AND h.task_id=? ORDER BY v.name",
        (actor["workspace"], task_id),
    )]


def head(db, workspace, task_id, name):
    row = db.execute(
        "SELECT version FROM artifact_heads WHERE workspace=? AND task_id=? AND name=?",
        (workspace, task_id, name),
    ).fetchone()
    return row["version"] if row else None


def required_artifacts(db, actor, requirements):
    if not isinstance(requirements, list) or len(requirements) > 32:
        raise Problem(422, "invalid_contribution")
    references = {}
    for entry in requirements:
        if not isinstance(entry, dict):
            raise Problem(422, "invalid_contribution")
        task_id = text(entry.get("task_id"), 64)
        name = text(entry.get("name"), 120)
        revision = text(entry.get("revision_id"), 64)
        get_task(db, actor, task_id)
        current = db.execute(
            "SELECT v.locator,v.sha256 FROM artifact_heads h JOIN artifact_versions v "
            "ON v.workspace=h.workspace AND v.id=h.version "
            "WHERE h.workspace=? AND h.task_id=? AND h.name=? AND h.version=?",
            (actor["workspace"], task_id, name, revision),
        ).fetchone()
        if current is None:
            raise Problem(409, "artifact_dependency_changed")
        references[(task_id, name, revision)] = dict(current)
    return references


def require_no_unfinished_tasks(db, actor, task_id, labels):
    if not labels:
        return
    params = {f"label{index}": label for index, label in enumerate(labels)}
    placeholders = ",".join(f":{key}" for key in params)
    blocker = db.execute(
        BLOCKED_TASKS +
        "SELECT 1 FROM task_labels l JOIN tasks t ON t.workspace=l.workspace AND t.id=l.task_id "
        "WHERE l.workspace=:workspace AND l.task_id<>:task_id AND t.state<>'done' "
        f"AND l.label IN ({placeholders}) AND t.id NOT IN (SELECT id FROM blocked_tasks) LIMIT 1",
        {**params, "workspace": actor["workspace"], "task_id": task_id},
    ).fetchone()
    if blocker:
        raise Problem(409, "task_blockers_present")


def contribution(db, actor, task_id, body, store):
    task = get_task(db, actor, task_id)
    expect_generation(task, body)
    if task["state"] != "active" or task["assignee"] != actor["principal"]:
        raise Problem(409, "task_not_assigned")
    lease = get_lease(db, actor, task_id)
    if lease is not None and lease["expires_at"] <= time.time():
        raise Problem(409, "lease_not_held")
    proposals = body.get("artifacts", [])
    memories = body.get("memories", [])
    done = body.get("complete", False)
    if (not isinstance(proposals, list) or len(proposals) > verification.MAX_ARTIFACTS
        or not isinstance(memories, list) or len(memories) > 10
        or type(done) is not bool or not (proposals or memories or done)
        or not all(isinstance(item, dict) for item in proposals + memories)):
        raise Problem(422, "invalid_contribution")
    if any(isinstance(memory.get("scope"), str) and memory["scope"].startswith("room:") for memory in memories):
        raise Problem(422, "room_publication_required")

    verification.verify(db, actor, task_id, body)
    require_no_unfinished_tasks(
        db, actor, task_id, task_labels(body.get("no_unfinished_tasks_with_labels", [])),
    )
    workspace = actor["workspace"]
    if done:
        for dependency in task["requires_tasks"]:
            if get_task(db, actor, dependency)["state"] != "done":
                raise Problem(409, "task_prerequisite_incomplete")
    parents = required_artifacts(db, actor, body.get("requires_artifacts", []))

    revisions = []
    names = set()
    for proposal in proposals:
        name = text(proposal.get("name"), 120)
        locator = text(proposal.get("locator"), 1500)
        content_digest = text(proposal.get("sha256"), 64)
        if name in names or not re.fullmatch("[0-9a-f]{64}", content_digest):
            raise Problem(422, "invalid_artifact")
        names.add(name)
        if head(db, workspace, task_id, name) != proposal.get("expected_revision_id"):
            raise Problem(409, "artifact_conflict")
        revision_id = uuid4().hex
        db.execute(
            "INSERT INTO artifact_versions VALUES (?,?,?,?,?,?)",
            (workspace, revision_id, task_id, name, locator, content_digest),
        )
        db.execute(
            "INSERT INTO artifact_heads VALUES (?,?,?,?) "
            "ON CONFLICT(workspace,task_id,name) DO UPDATE SET version=excluded.version",
            (workspace, task_id, name, revision_id),
        )
        db.executemany(
            "INSERT INTO artifact_dependencies VALUES (?,?,?,?,?)",
            [(workspace, revision_id, parent_task, parent_name, version)
             for parent_task, parent_name, version in sorted(parents)],
        )
        revisions.append({"name": name, "revision_id": revision_id})

    inconsistent = db.execute(
        "SELECT 1 FROM artifact_heads h JOIN artifact_dependencies d "
        "ON h.workspace=d.workspace AND h.version=d.version "
        "LEFT JOIN artifact_heads dependency ON dependency.workspace=d.workspace "
        "AND dependency.task_id=d.task_id AND dependency.name=d.name "
        "WHERE h.workspace=? AND (dependency.version IS NULL OR dependency.version<>d.required_version) LIMIT 1",
        (workspace,),
    ).fetchone()
    if inconsistent:
        raise Problem(409, "artifact_revalidation_required")
    for parent_task, name, version in parents:
        if head(db, workspace, parent_task, name) != version:
            raise Problem(409, "artifact_dependency_changed")

    memory_versions = [store.publish(db, actor, memory) for memory in memories]
    db.executemany(
        "INSERT INTO version_task_origins VALUES (?,?,?)",
        [(memory["revision_id"], workspace, task_id) for memory in memory_versions],
    )
    if len(memory_versions) > 1:
        store.require_live_publications(db, actor, [memory["revision_id"] for memory in memory_versions])
    db.execute(
        "UPDATE tasks SET state=?,generation=generation+1 WHERE workspace=? AND id=?",
        ("done" if done else "active", workspace, task_id),
    )
    if done:
        db.execute("DELETE FROM task_leases WHERE workspace=? AND task_id=?", (workspace, task_id))
    return {"task": get_task(db, actor, task_id), "artifacts": revisions, "memories": memory_versions}


def task_context(db, actor, task_id):
    task = get_task(db, actor, task_id)
    task_view = {"kind": "task", "revision_id": f"task:{task_id}:{task['generation']}", **task}
    return [task_view, *({"kind": "artifact", **row} for row in artifacts(db, actor, task_id))]


def retire_artifact(db, actor, task_id, body):
    """Retire current pointers without deleting immutable artifact records."""
    if actor["role"] != "admin":
        raise Problem(403, "artifact_retirement_denied")
    get_task(db, actor, task_id)
    name = text(body.get("name"), 120)
    expected = text(body.get("expected_revision_id"), 64)
    cascade = body.get("cascade", False)
    if type(cascade) is not bool:
        raise Problem(422, "invalid_input")
    workspace = actor["workspace"]
    if head(db, workspace, task_id, name) != expected:
        raise Problem(409, "artifact_conflict")
    rows = db.execute(
        "WITH RECURSIVE outdated(version) AS (SELECT :revision UNION "
        "SELECT d.version FROM artifact_dependencies d JOIN outdated o ON o.version=d.required_version "
        "JOIN artifact_heads h ON h.workspace=d.workspace AND h.version=d.version "
        "WHERE d.workspace=:workspace) "
        "SELECT h.task_id,h.name,h.version FROM artifact_heads h JOIN outdated o ON o.version=h.version "
        "WHERE h.workspace=:workspace ORDER BY h.task_id,h.name",
        {"revision": expected, "workspace": workspace},
    ).fetchall()
    if len(rows) > 1 and not cascade:
        raise Problem(409, "artifact_has_dependents")
    task_ids = sorted({row["task_id"] for row in rows})
    markers = ",".join("?" for _ in task_ids)
    task_ids = [row["id"] for row in db.execute(
        f"WITH RECURSIVE affected(id) AS (SELECT id FROM tasks WHERE workspace=? AND id IN ({markers}) "
        "UNION SELECT d.task_id FROM task_dependencies d JOIN affected a ON a.id=d.prerequisite "
        "JOIN tasks t ON t.workspace=d.workspace AND t.id=d.task_id "
        "WHERE d.workspace=? AND t.state='done') SELECT id FROM affected ORDER BY id",
        (workspace, *task_ids, workspace),
    )]
    for affected in task_ids:
        get_task(db, actor, affected)
    db.executemany("DELETE FROM artifact_heads WHERE workspace=? AND task_id=? AND name=?",
                   [(workspace, row["task_id"], row["name"]) for row in rows])
    db.executemany(
        "UPDATE tasks SET state='needs_review',generation=generation+1 WHERE workspace=? AND id=?",
        [(workspace, affected) for affected in task_ids],
    )
    retired_memories = db.executemany(
        "INSERT OR IGNORE INTO retired_task_memory SELECT revision_id FROM version_task_origins "
        "WHERE workspace=? AND task_id=?",
        [(workspace, affected) for affected in task_ids],
    ).rowcount
    if retired_memories:
        db.execute("INSERT INTO workspace_events(workspace,kind,scope,owner) VALUES (?,?,'team','')",
                   (workspace, "task_memory_retired"))
    return {"retired": [dict(row) for row in rows]}
