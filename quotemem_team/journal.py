"""Event-backed conservative context validation."""

from .search import rank, terms
from .visibility import scoped, visible_sql


SCHEMA = """
CREATE TABLE IF NOT EXISTS context_checks(
    context_id TEXT PRIMARY KEY REFERENCES contexts(id) ON DELETE CASCADE,
    checked_through INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS context_required_keys(
    context_id TEXT PRIMARY KEY REFERENCES contexts(id) ON DELETE CASCADE,
    keys TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS journal_floors(
    workspace TEXT PRIMARY KEY, compacted_through INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS context_rank_limits(
    context_id TEXT PRIMARY KEY REFERENCES contexts(id) ON DELETE CASCADE,
    max_items INTEGER NOT NULL, cutoff TEXT
);
CREATE TABLE IF NOT EXISTS workspace_events(
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    workspace TEXT NOT NULL, kind TEXT NOT NULL,
    scope TEXT NOT NULL, owner TEXT NOT NULL, task_id TEXT
);
CREATE INDEX IF NOT EXISTS workspace_events_since ON workspace_events(workspace,seq);
CREATE TABLE IF NOT EXISTS memory_event_heads(
    seq INTEGER PRIMARY KEY REFERENCES workspace_events(seq) ON DELETE CASCADE,
    key TEXT NOT NULL, previous_revision TEXT, next_revision TEXT NOT NULL
);
DROP TRIGGER IF EXISTS journal_memory;
CREATE TRIGGER journal_memory AFTER UPDATE OF current ON memories
WHEN old.current IS NOT new.current BEGIN
    INSERT INTO workspace_events(workspace,kind,scope,owner)
    VALUES(new.workspace,'memory',new.scope,new.owner);
    INSERT INTO memory_event_heads(seq,key,previous_revision,next_revision)
    VALUES(last_insert_rowid(),new.key,old.current,new.current);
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
CREATE TRIGGER IF NOT EXISTS journal_artifact_retired AFTER DELETE ON artifact_heads BEGIN
    INSERT INTO workspace_events(workspace,kind,scope,owner,task_id)
    VALUES(old.workspace,'artifact','team','',old.task_id);
END;
"""


EVIDENCE_EVENT_MIGRATION = """
ALTER TABLE workspace_events ADD COLUMN evidence_id TEXT;
DROP TRIGGER journal_withdrawal;
DROP TRIGGER journal_evidence_restricted;
CREATE TRIGGER journal_withdrawal AFTER UPDATE OF withdrawn ON evidence
WHEN old.withdrawn<>new.withdrawn BEGIN
    INSERT INTO workspace_events(workspace,kind,scope,owner,evidence_id)
    VALUES(new.workspace,CASE WHEN new.withdrawn=1 THEN 'evidence' ELSE 'evidence_changed' END,
           new.scope,new.owner,new.id);
END;
CREATE TRIGGER journal_evidence_restricted AFTER UPDATE OF scope ON evidence
WHEN old.scope<>new.scope BEGIN
    INSERT INTO workspace_events(workspace,kind,scope,owner,evidence_id)
    VALUES(new.workspace,CASE WHEN new.scope='private' THEN 'evidence' ELSE 'evidence_changed' END,
           old.scope,new.owner,new.id);
END;
"""

SEMANTIC_EVENT_MIGRATION = """
CREATE TRIGGER IF NOT EXISTS journal_semantic_insert AFTER INSERT ON room_memory_vectors BEGIN
    INSERT INTO workspace_events(workspace,kind,scope,owner)
    VALUES(new.workspace,'semantic_vector','room:'||new.room_id,'');
END;
CREATE TRIGGER IF NOT EXISTS journal_semantic_delete AFTER DELETE ON room_memory_vectors BEGIN
    INSERT INTO workspace_events(workspace,kind,scope,owner)
    VALUES(old.workspace,'semantic_vector','room:'||old.room_id,'');
END;
CREATE TRIGGER IF NOT EXISTS journal_semantic_update AFTER UPDATE ON room_memory_vectors BEGIN
    INSERT INTO workspace_events(workspace,kind,scope,owner)
    VALUES(new.workspace,'semantic_vector','room:'||new.room_id,'');
    INSERT INTO workspace_events(workspace,kind,scope,owner)
    SELECT old.workspace,'semantic_vector','room:'||old.room_id,'' WHERE old.workspace<>new.workspace;
END;
DELETE FROM context_checks WHERE context_id IN (SELECT context_id FROM context_query_vectors);
"""


def floor(db, workspace):
    row = db.execute("SELECT compacted_through FROM journal_floors WHERE workspace=?",
                     (workspace,)).fetchone()
    return row[0] if row else 0


def watermark(db, workspace):
    latest = db.execute(
        "SELECT coalesce(max(seq),0) FROM workspace_events WHERE workspace=?", (workspace,)
    ).fetchone()[0]
    return max(latest, floor(db, workspace))


def compact(db, workspace, keep):
    event = db.execute(
        "SELECT seq FROM workspace_events WHERE workspace=? ORDER BY seq DESC LIMIT 1 OFFSET ?",
        (workspace, keep),
    ).fetchone()
    if event is None:
        return 0
    through = event["seq"]
    db.execute(
        "INSERT INTO journal_floors VALUES (?,?) "
        "ON CONFLICT(workspace) DO UPDATE SET compacted_through=excluded.compacted_through",
        (workspace, through),
    )
    return db.execute("DELETE FROM workspace_events WHERE workspace=? AND seq<=?",
                      (workspace, through)).rowcount


def record_check(db, context, sequence):
    db.execute(
        "INSERT INTO context_checks VALUES (?,?) "
        "ON CONFLICT(context_id) DO UPDATE SET checked_through=excluded.checked_through "
        "WHERE checked_through<excluded.checked_through",
        (context, sequence),
    )


def selected_evidence(db, selected):
    if not selected:
        return set()
    roots = ",".join("(?)" for _ in selected)
    return {row[0] for row in db.execute(
        f"WITH RECURSIVE ancestry(id) AS (VALUES {roots} UNION "
        "SELECT d.parent FROM version_dependencies d JOIN ancestry a ON a.id=d.child) "
        "SELECT v.evidence_id FROM ancestry a JOIN versions v ON v.id=a.id",
        tuple(selected),
    )}


def needs_selection(db, actor, context, task_id, query, selected, cutoff, required_keys, shared_only=False,
                    *, decision_fallback=False):
    check = db.execute(
        "SELECT checked_through FROM context_checks WHERE context_id=?", (context,)
    ).fetchone()
    if check is None or check["checked_through"] < floor(db, actor["workspace"]):
        return True
    # A restricted audience cannot feed a broader audience's revisions.
    # Task and artifact data can only affect their named section.
    events = db.execute(
        "SELECT e.kind,h.key,h.previous_revision,h.next_revision,e.evidence_id,"
        "EXISTS(SELECT 1 FROM problem_proposals p WHERE p.workspace=e.workspace "
        "AND p.evidence_id=e.evidence_id AND p.task_id IS NOT NULL) AS task_lineage,"
        "before.assertion AS previous_assertion,after.assertion AS next_assertion,after.memory_id,"
        "before.kind AS previous_kind,after.kind AS next_kind,"
        "EXISTS(SELECT 1 FROM version_dependencies WHERE parent=h.previous_revision) AS has_dependents "
        "FROM workspace_events e LEFT JOIN memory_event_heads h ON h.seq=e.seq "
        "LEFT JOIN versions before ON before.id=h.previous_revision "
        "LEFT JOIN versions after ON after.id=h.next_revision "
        "WHERE e.workspace=:workspace AND e.seq>:since AND ("
        "(e.kind IN ('memory','evidence') AND (NOT :shared_only OR e.scope<>'private') AND " + visible_sql("e") + ") OR "
        "(e.kind IN ('task','artifact') AND e.task_id=:task_id) OR "
        "e.kind NOT IN ('memory','evidence','task','artifact','room_created','audience_changed',"
        "'memory_proposed','memory_withdrawn','semantic_vector')) "
        "ORDER BY e.seq LIMIT 129",
        {**scoped(actor), "since": check["checked_through"], "task_id": task_id, "shared_only": shared_only},
    ).fetchall()
    if len(events) > 128:
        return True
    query_terms = terms(query)
    evidence = None
    for event in events:
        if event["kind"] == "evidence":
            # Known restrictions only remove candidates. Task lineage also
            # reaches revisions through edges outside version_dependencies.
            if event["evidence_id"] is None or cutoff is None or event["task_lineage"]:
                return True
            if evidence is None:
                evidence = selected_evidence(db, selected)
            if event["evidence_id"] in evidence:
                return True
            continue
        if (event["kind"] != "memory" or not event["key"] or event["has_dependents"]
            or event["next_assertion"] is None
            or (event["previous_revision"] is not None and event["previous_assertion"] is None)):
            return True
        # Imported chat has speaker and session postings outside the assertion.
        if event["key"].startswith("compat-") or event["key"] in required_keys or event["previous_revision"] in selected:
            return True
        new_rank = rank(query_terms, event["key"], event["memory_id"], event["next_assertion"],
                        decision_fallback=decision_fallback and event["next_kind"] == "decision")
        # If the view hit its item cap, a strictly later eligible contender
        # cannot alter any of the earlier byte-budget choices.
        if new_rank is not None and (cutoff is None or new_rank <= cutoff):
            return True
        if cutoff is None and event["previous_assertion"] is not None:
            if rank(query_terms, event["key"], event["memory_id"], event["previous_assertion"],
                    decision_fallback=decision_fallback and event["previous_kind"] == "decision"):
                return True
    return False
