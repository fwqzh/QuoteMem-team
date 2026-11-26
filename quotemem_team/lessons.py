"""Versioned lessons and independently sourced application outcomes."""

from uuid import uuid4

from .store import INACCESSIBLE_REVISIONS, Problem, text


SCHEMA = """
CREATE TABLE IF NOT EXISTS lesson_specs(
    revision_id TEXT PRIMARY KEY REFERENCES versions(id),
    applicability TEXT NOT NULL, limitations TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS lesson_feedback(
    id TEXT PRIMARY KEY, workspace TEXT NOT NULL, revision_id TEXT NOT NULL,
    task_id TEXT NOT NULL, author TEXT NOT NULL, outcome TEXT NOT NULL,
    evidence_id TEXT NOT NULL REFERENCES evidence(id)
);
CREATE INDEX IF NOT EXISTS lesson_feedback_by_revision ON lesson_feedback(workspace,revision_id);
"""


def validate(value):
    if not isinstance(value, dict):
        raise Problem(422, "invalid_lesson")
    return text(value.get("applicability"), 1200), text(value.get("limitations", "None recorded"), 1200)


def find(db, actor, revision):
    row = db.execute(
        INACCESSIBLE_REVISIONS +
        "SELECT m.scope,m.owner FROM lesson_specs l JOIN versions v ON v.id=l.revision_id "
        "JOIN memories m ON m.id=v.memory_id WHERE m.workspace=:workspace "
        "AND v.id=:revision AND (m.scope='team' OR m.owner=:owner) "
        "AND v.id NOT IN (SELECT id FROM invalid)",
        {"workspace": actor["workspace"], "revision": revision, "owner": actor["principal"]},
    ).fetchone()
    if row is None:
        raise Problem(404, "not_found")
    return row


def publish_feedback(db, actor, revision, body, store, read_task):
    lesson = find(db, actor, revision)
    task = read_task(db, actor, text(body.get("task_id"), 64))
    evidence = store.read_evidence(db, actor, text(body.get("evidence_id"), 64))
    outcome = text(body.get("outcome"), 1000)
    if lesson["scope"] == "team" and evidence["scope"] != "team":
        raise Problem(422, "private_evidence")
    ref = uuid4().hex
    db.execute("INSERT INTO lesson_feedback VALUES (?,?,?,?,?,?,?)",
               (ref, actor["workspace"], revision, task["id"], actor["principal"], outcome,
                evidence["evidence_id"]))
    return {"feedback_id": ref}


def feedback(db, actor, revision, read_task):
    lesson = find(db, actor, revision)
    rows = db.execute(
        "SELECT f.id AS feedback_id,f.task_id,f.author,f.outcome,f.evidence_id "
        "FROM lesson_feedback f JOIN evidence e ON e.id=f.evidence_id "
        "WHERE f.workspace=? AND f.revision_id=? AND e.withdrawn=0 "
        "AND (e.scope='team' OR (?='private' AND e.owner=?)) ORDER BY f.rowid DESC",
        (actor["workspace"], revision, lesson["scope"], actor["principal"]),
    )
    items = []
    for row in rows:
        try:
            read_task(db, actor, row["task_id"])
        except Problem as error:
            if error.status != 404:
                raise
            continue
        items.append(dict(row))
        if len(items) >= 100:
            break
    return {"items": items}
