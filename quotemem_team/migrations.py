"""Explicit, transactional schema setup for the collaboration store."""

import sqlite3

from .evidence_lifecycle import SCHEMA as EVIDENCE_LIFECYCLE_SCHEMA


SCHEMA_VERSION = 8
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
    5: """
ALTER TABLE members RENAME TO members_v4;
CREATE TABLE members(
    workspace TEXT NOT NULL, principal TEXT NOT NULL, role TEXT NOT NULL,
    PRIMARY KEY(workspace,principal)
);
CREATE TABLE credentials(
    id TEXT NOT NULL UNIQUE, token_hash TEXT NOT NULL PRIMARY KEY,
    workspace TEXT NOT NULL, principal TEXT NOT NULL, label TEXT NOT NULL,
    created_at REAL NOT NULL, revoked_at REAL,
    FOREIGN KEY(workspace,principal) REFERENCES members(workspace,principal)
);
CREATE INDEX credentials_principal ON credentials(workspace,principal) WHERE revoked_at IS NULL;
INSERT INTO members SELECT workspace,principal,role FROM members_v4;
INSERT INTO credentials(id,token_hash,workspace,principal,label,created_at)
SELECT lower(hex(randomblob(16))),token_hash,workspace,principal,'legacy',CAST(strftime('%s','now') AS REAL)
FROM members_v4 WHERE token_hash IS NOT NULL;
DROP TABLE members_v4;
""",
    8: EVIDENCE_LIFECYCLE_SCHEMA,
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


def migrate(db, initial_schema, room_schema, upgrade_rooms):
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
        if identity == 0:
            tables = {row[0] for row in db.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
            )}
            if tables and not {"members", "evidence", "contexts"} <= tables:
                raise RuntimeError("Database is not a recognized workspace")
        for version in range(current + 1, SCHEMA_VERSION + 1):
            if version == 7:
                upgrade_rooms(db)
            else:
                script = {1: initial_schema, 6: room_schema, **MIGRATIONS}[version]
                apply_statements(db, script)
            db.execute(f"PRAGMA user_version={version}")
        db.execute(f"PRAGMA application_id={APPLICATION_ID}")
        db.commit()
    except BaseException:
        db.rollback()
        raise
