"""Explicit, transactional schema setup for the collaboration store."""

import sqlite3

from .delivery import MIGRATION as DELIVERY_MIGRATION
from .intake_schema import MIGRATION as INTAKE_MIGRATION
from .journal import EVIDENCE_EVENT_MIGRATION, SEMANTIC_EVENT_MIGRATION
from .memory_index import COVERAGE_MIGRATION, MIGRATION as MEMORY_INDEX_MIGRATION, rebuild_projection
from .positioning import MIGRATION as POSITION_MIGRATION
from .rooms import MIGRATION as ROOM_MIGRATION
from . import room_history
from .semantic import MIGRATION as SEMANTIC_MIGRATION
from .sharing import MIGRATION as SHARING_MIGRATION


SCHEMA_VERSION = 24
APPLICATION_ID = 0x51544D31  # QTM1

MIGRATIONS = {
    2: """
CREATE TABLE IF NOT EXISTS context_roles(
    id TEXT PRIMARY KEY REFERENCES contexts(id) ON DELETE CASCADE, role TEXT NOT NULL
);
""",
    3: """
CREATE TABLE IF NOT EXISTS task_labels(
    workspace TEXT NOT NULL, task_id TEXT NOT NULL, label TEXT NOT NULL,
    PRIMARY KEY(workspace,task_id,label),
    FOREIGN KEY(workspace,task_id) REFERENCES tasks(workspace,id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS task_labels_lookup ON task_labels(workspace,label,task_id);
""",
    # A cached cutoff and event watermark can only prove results under the
    # ranking that produced them. Force a complete selection on first refresh.
    4: "DELETE FROM context_checks;",
    5: EVIDENCE_EVENT_MIGRATION,
    6: ROOM_MIGRATION,
    7: SHARING_MIGRATION,
    8: DELIVERY_MIGRATION,
    9: POSITION_MIGRATION,
    10: MEMORY_INDEX_MIGRATION,
    11: INTAKE_MIGRATION,
    12: COVERAGE_MIGRATION,
    14: """
CREATE TABLE IF NOT EXISTS quote_withdrawal_schedule(
    job_id TEXT PRIMARY KEY REFERENCES quote_withdrawals(id),
    attempts INTEGER NOT NULL,
    retry_at REAL NOT NULL
);
""",
    15: SEMANTIC_MIGRATION,
    16: SEMANTIC_EVENT_MIGRATION,
    17: """
DROP INDEX IF EXISTS room_memory_vectors_by_room;
CREATE INDEX IF NOT EXISTS room_memory_vectors_by_space ON room_memory_vectors(workspace,room_id,space);
""",
    18: "CREATE INDEX IF NOT EXISTS memory_event_heads_key ON memory_event_heads(key,seq);",
    # Version 19 was used by the experimental posting-length index.
    19: "",
    20: room_history.MIGRATION,
    21: """
CREATE TABLE IF NOT EXISTS handoff_drafts(
    id TEXT PRIMARY KEY, workspace TEXT NOT NULL, room_id TEXT NOT NULL, principal TEXT NOT NULL,
    sources TEXT NOT NULL, private_text TEXT, fingerprint TEXT NOT NULL, base_epoch INTEGER NOT NULL,
    state TEXT NOT NULL CHECK(state IN ('pending','dismissed','confirmed')),
    revision_id TEXT UNIQUE REFERENCES versions(id),
    UNIQUE(workspace,room_id,principal,fingerprint),
    FOREIGN KEY(workspace,room_id) REFERENCES rooms(workspace,id)
);
CREATE INDEX IF NOT EXISTS pending_handoffs ON handoff_drafts(workspace,room_id,principal,state);
""",
    22: """
CREATE TABLE IF NOT EXISTS handoff_semantics(
    draft_id TEXT PRIMARY KEY REFERENCES handoff_drafts(id), spec TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS handoff_scans(
    workspace TEXT NOT NULL, room_id TEXT NOT NULL, principal TEXT NOT NULL,
    through_seq INTEGER NOT NULL DEFAULT 0, worker TEXT, lease_until REAL,
    PRIMARY KEY(workspace,room_id,principal),
    FOREIGN KEY(workspace,room_id) REFERENCES rooms(workspace,id)
);
""",
    23: """
CREATE TABLE IF NOT EXISTS handoff_change_scans(
    workspace TEXT NOT NULL, room_id TEXT NOT NULL, principal TEXT NOT NULL,
    through_seq INTEGER NOT NULL DEFAULT 0, worker TEXT, lease_until REAL,
    PRIMARY KEY(workspace,room_id,principal),
    FOREIGN KEY(workspace,room_id) REFERENCES rooms(workspace,id)
);
""",
    24: """
CREATE TABLE IF NOT EXISTS team_invites(
    id TEXT PRIMARY KEY, workspace TEXT NOT NULL, room_id TEXT NOT NULL,
    secret_hash TEXT NOT NULL, issuer TEXT NOT NULL,
    expires_at INTEGER, capacity INTEGER, revoked INTEGER NOT NULL DEFAULT 0,
    FOREIGN KEY(workspace,room_id) REFERENCES rooms(workspace,id)
);
CREATE TABLE IF NOT EXISTS team_enrollments(
    invite_id TEXT NOT NULL REFERENCES team_invites(id), principal TEXT NOT NULL,
    device_hash TEXT NOT NULL UNIQUE, joined_at INTEGER NOT NULL,
    PRIMARY KEY(invite_id,principal)
);
""",
}


def apply_statements(db, script):
    statement = ""
    for line in script.splitlines(keepends=True):
        statement += line
        if sqlite3.complete_statement(statement):
            db.execute(statement)
            statement = ""
    if statement.strip():
        raise ValueError("Incomplete migration SQL")


def migrate(db, initial_schema, *, system_tables=()):
    # executescript() can implicitly commit a connection. Execute each complete
    # DDL statement on the same transaction as the version update instead.
    db.execute("BEGIN IMMEDIATE")
    try:
        identity = db.execute("PRAGMA application_id").fetchone()[0]
        if identity not in (0, APPLICATION_ID):
            raise RuntimeError("Database belongs to another application")
        current = db.execute("PRAGMA user_version").fetchone()[0]
        if current > SCHEMA_VERSION:
            raise RuntimeError(f"Workspace schema {current} is newer than this service")
        if current >= 5 and "evidence_id" not in {row[1] for row in db.execute("PRAGMA table_info(workspace_events)")}:
            raise RuntimeError("Workspace database belongs to a different schema branch")
        if identity == 0:
            tables = {row[0] for row in db.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
            )}
            tables.difference_update(system_tables)
            if tables and not {"members", "evidence", "contexts"} <= tables:
                raise RuntimeError("Database is not a recognized workspace")
        for version in range(current + 1, SCHEMA_VERSION + 1):
            if version == 17:
                for table in ("room_memory_vectors", "context_query_vectors"):
                    columns = {row[1] for row in db.execute(f"PRAGMA table_info({table})")}
                    if "space" not in columns:
                        db.execute(f"ALTER TABLE {table} ADD COLUMN space TEXT NOT NULL DEFAULT 'compatible'")
            if version == 13:
                from .receipts import MIGRATION as RECEIPT_MIGRATION

                apply_statements(db, RECEIPT_MIGRATION)
            else:
                apply_statements(db, initial_schema if version == 1 else MIGRATIONS[version])
            if version == 20:
                room_history.backfill(db)
            db.execute(f"PRAGMA user_version={version}")
        if current < 12:
            rebuild_projection(db)
        db.execute(f"PRAGMA application_id={APPLICATION_ID}")
        db.commit()
    except BaseException:
        db.rollback()
        raise
