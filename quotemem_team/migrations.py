"""Explicit, transactional schema setup for the collaboration store."""

import sqlite3


SCHEMA_VERSION = 1
APPLICATION_ID = 0x51544D31  # QTM1


def apply_statements(db, script):
    statement = ""
    for line in script.splitlines(keepends=True):
        statement += line
        if sqlite3.complete_statement(statement):
            db.execute(statement)
            statement = ""
    if statement.strip():
        raise ValueError("Incomplete migration SQL")


def migrate(db, initial_schema):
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
        if current == 0:
            apply_statements(db, initial_schema)
            db.execute("PRAGMA user_version=1")
        db.execute(f"PRAGMA application_id={APPLICATION_ID}")
        db.commit()
    except BaseException:
        db.rollback()
        raise
