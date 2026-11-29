"""One-time, read-only import from a legacy Team database."""

import os
import sqlite3
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

from .heavenbase import mark_workspace
from .migrations import APPLICATION_ID
from .store import Store


def migrate_legacy(source, destination):
    """Snapshot the input, upgrade a private copy, then publish the directory."""
    source = Path(source).resolve(strict=True)
    destination = Path(destination).absolute()
    if not destination.parent.is_dir() or os.path.lexists(destination):
        raise ValueError("Destination must be a new directory under an existing parent")
    with TemporaryDirectory(prefix=".quotemem-team-import-", dir=destination.parent) as stage:
        staging = Path(stage) / "authority"
        staging.mkdir(mode=0o700)
        snapshot = staging / "memory.db"
        snapshot.touch(mode=0o600, exist_ok=False)
        with (
            closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)) as original,
            closing(sqlite3.connect(snapshot)) as backup,
        ):
            original.backup(backup)
            source_version = backup.execute("PRAGMA user_version").fetchone()[0]
            identity = backup.execute("PRAGMA application_id").fetchone()[0]
            tables = {row[0] for row in backup.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if identity not in (0, APPLICATION_ID) or not {"members", "evidence", "memories", "versions"} <= tables:
                raise ValueError("Source is not a recognized Team database")
        mark_workspace(staging)
        store = Store(staging)
        try:
            with store.transaction() as db:
                if (db.execute("PRAGMA quick_check").fetchone()[0] != "ok"
                        or db.execute("PRAGMA foreign_key_check").fetchone()):
                    raise RuntimeError("Legacy Team snapshot failed integrity checks")
                counts = {
                    table: db.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
                    for table in ("rooms", "evidence", "memories", "versions", "contexts", "operations")
                }
                target_version = db.execute("PRAGMA user_version").fetchone()[0]
            with store.authority.connection() as db:
                busy, _, _ = db.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
                if busy:
                    raise RuntimeError("Migrated database could not checkpoint its write log")
        finally:
            store.close()
        # The workspace registry stores absolute paths. Publish only the
        # verified database; the destination registers it on its first open.
        ready = Path(stage) / "verified"
        ready.mkdir(mode=0o700)
        os.rename(snapshot, ready / snapshot.name)
        mark_workspace(ready)
        if os.path.lexists(destination):
            raise ValueError("Destination appeared while the snapshot was being prepared")
        os.rename(ready, destination)
    return {"source_schema": source_version, "target_schema": target_version, "counts": counts,
            "authority_dir": str(destination)}
