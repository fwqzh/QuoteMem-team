"""Event-backed conservative context validation."""

SCHEMA = """
CREATE TABLE IF NOT EXISTS context_checks(
    context_id TEXT PRIMARY KEY REFERENCES contexts(id) ON DELETE CASCADE,
    checked_through INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS workspace_events(
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    workspace TEXT NOT NULL, kind TEXT NOT NULL,
    scope TEXT NOT NULL, owner TEXT NOT NULL, task_id TEXT
);
CREATE INDEX IF NOT EXISTS workspace_events_since ON workspace_events(workspace,seq);
CREATE TRIGGER IF NOT EXISTS journal_memory AFTER UPDATE OF current ON memories
WHEN old.current IS NOT new.current BEGIN
    INSERT INTO workspace_events(workspace,kind,scope,owner)
    VALUES(new.workspace,'memory',new.scope,new.owner);
END;
CREATE TRIGGER IF NOT EXISTS journal_withdrawal AFTER UPDATE OF withdrawn ON evidence
WHEN old.withdrawn<>new.withdrawn BEGIN
    INSERT INTO workspace_events(workspace,kind,scope,owner)
    VALUES(new.workspace,'evidence',new.scope,new.owner);
END;
CREATE TRIGGER IF NOT EXISTS journal_evidence_restricted AFTER UPDATE OF scope ON evidence
WHEN old.scope<>new.scope BEGIN
    INSERT INTO workspace_events(workspace,kind,scope,owner)
    VALUES(new.workspace,'evidence',old.scope,new.owner);
END;
CREATE TRIGGER IF NOT EXISTS journal_task AFTER UPDATE ON tasks BEGIN
    INSERT INTO workspace_events(workspace,kind,scope,owner,task_id)
    VALUES(new.workspace,'task','team','',new.id);
END;
CREATE TRIGGER IF NOT EXISTS journal_artifact_created AFTER INSERT ON artifact_heads BEGIN
    INSERT INTO workspace_events(workspace,kind,scope,owner,task_id)
    VALUES(new.workspace,'artifact','team','',new.task_id);
END;
CREATE TRIGGER IF NOT EXISTS journal_artifact_updated AFTER UPDATE ON artifact_heads BEGIN
    INSERT INTO workspace_events(workspace,kind,scope,owner,task_id)
    VALUES(new.workspace,'artifact','team','',new.task_id);
END;
"""


def watermark(db, workspace):
    return db.execute(
        "SELECT coalesce(max(seq),0) FROM workspace_events WHERE workspace=?", (workspace,)
    ).fetchone()[0]


def record_check(db, context, sequence):
    db.execute(
        "INSERT INTO context_checks VALUES (?,?) "
        "ON CONFLICT(context_id) DO UPDATE SET checked_through=excluded.checked_through",
        (context, sequence),
    )


def needs_selection(db, actor, context, task_id):
    check = db.execute(
        "SELECT checked_through FROM context_checks WHERE context_id=?", (context,)
    ).fetchone()
    if check is None:
        return True
    # Private sources and revisions cannot feed another principal's published
    # revisions. Task and artifact data can only affect their named section.
    return db.execute(
        "SELECT 1 FROM workspace_events WHERE workspace=? AND seq>? AND ("
        "(kind IN ('memory','evidence') AND (scope='team' OR owner=?)) OR "
        "(kind IN ('task','artifact') AND task_id=?) OR "
        "kind NOT IN ('memory','evidence','task','artifact')) LIMIT 1",
        (actor["workspace"], check["checked_through"], actor["principal"], task_id),
    ).fetchone() is not None
