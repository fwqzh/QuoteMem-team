"""Versioned lessons and independently sourced application outcomes."""

from uuid import uuid4

from .store import Problem, Store, text
from .visibility import permits_derivation, scoped, visible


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
    if db.execute("SELECT 1 FROM lesson_specs WHERE revision_id=?", (revision,)).fetchone() is None:
        raise Problem(404, "not_found")
    return Store.authorized_revision(db, actor, revision)


def publish_feedback(db, actor, revision, body, store, read_task):
    lesson = find(db, actor, revision)
    task = read_task(db, actor, text(body.get("task_id"), 64))
    evidence = store.read_evidence(db, actor, text(body.get("evidence_id"), 64))
    outcome = text(body.get("outcome"), 1000)
    if not permits_derivation(lesson["scope"], evidence["scope"]):
        raise Problem(422, "private_evidence" if evidence["scope"] == "private" else "restricted_evidence")
    ref = uuid4().hex
    db.execute("INSERT INTO lesson_feedback VALUES (?,?,?,?,?,?,?)",
               (ref, actor["workspace"], revision, task["id"], actor["principal"], outcome,
                evidence["evidence_id"]))
    return {"feedback_id": ref}


def feedback(db, actor, revision, read_task, *, only=None):
    lesson = find(db, actor, revision)
    rows = db.execute(
        "SELECT f.id AS feedback_id,f.task_id,f.author,f.outcome,f.evidence_id "
        "FROM lesson_feedback f JOIN evidence e ON e.id=f.evidence_id "
        "WHERE f.workspace=:workspace AND f.revision_id=:revision AND e.withdrawn=0 "
        "AND " + visible("e", scope=":lesson_scope", private=":lesson_scope='private'") +
        " AND (:only IS NULL OR f.id=:only) ORDER BY f.rowid DESC",
        {**scoped(actor), "revision": revision, "lesson_scope": lesson["scope"], "only": only},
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
