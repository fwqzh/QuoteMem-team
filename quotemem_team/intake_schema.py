"""Schema for versioned sharing drafts and decisions."""

MIGRATION = """
CREATE TABLE room_intakes(
    id TEXT PRIMARY KEY, workspace TEXT NOT NULL, room_id TEXT NOT NULL, principal TEXT NOT NULL,
    credential TEXT NOT NULL, operation_id TEXT NOT NULL, fingerprint TEXT NOT NULL,
    evidence_id TEXT NOT NULL REFERENCES evidence(id), task_id TEXT, task_generation INTEGER,
    created_at REAL NOT NULL, UNIQUE(workspace,room_id,principal,operation_id)
);
CREATE TABLE sharing_candidates(
    id TEXT PRIMARY KEY, intake_id TEXT NOT NULL REFERENCES room_intakes(id), ordinal INTEGER NOT NULL,
    category TEXT NOT NULL, suggested_action TEXT NOT NULL, audience TEXT NOT NULL, rationale TEXT NOT NULL,
    excerpt_span TEXT NOT NULL, support_id TEXT REFERENCES evidence(id), support_span TEXT,
    state TEXT NOT NULL, room_version INTEGER NOT NULL, member_version INTEGER NOT NULL,
    decision_room_version INTEGER, decision_member_version INTEGER,
    decision_kind TEXT, decision_actor TEXT, decision_at REAL, revision_id TEXT REFERENCES versions(id),
    UNIQUE(intake_id,ordinal)
);
CREATE TABLE room_evidence_spans(
    evidence_id TEXT PRIMARY KEY REFERENCES evidence(id), source_id TEXT NOT NULL REFERENCES evidence(id),
    quote_span TEXT NOT NULL
);
CREATE INDEX sharing_feedback ON room_intakes(workspace,room_id,principal,created_at DESC);
CREATE TRIGGER withdraw_narrowed_copies AFTER UPDATE OF scope ON evidence
WHEN new.scope='private' AND old.scope<>'private' BEGIN
    UPDATE evidence SET withdrawn=1 WHERE source_evidence_id=new.id AND withdrawn=0;
END;
"""
