"""QuoteMem's explicit HeavenBase workspace and Team transaction adapter.

Team's exact receipts, task guards, proofs and Room ACLs use a separate schema
inside the same authority transaction as its memory mutations. QuoteMem's
personal HTTP ingest does not participate in that transaction.
"""

import os
from contextlib import contextmanager
from pathlib import Path


MARKER = "quotemem-team.workspace"
FORMAT = "quotemem-team:heavenbase:1\n"
BOOTSTRAP_TABLES = frozenset({
    "sys_catalog", "sys_metaschema", "sys_capsule", "hb_gram_meta", "hb_gram_keywords", "hb_gram_postings",
})


def mark_workspace(root):
    (root / MARKER).write_text(FORMAT, encoding="utf-8")


def _ensure_private_root(root):
    """Create the authority directory with the platform's private semantics.

    POSIX keeps QuoteMem-team's historical ``0700`` directory. Windows chmod
    bits do not express privacy, so the directory is created by QuoteMem's
    native helper, which applies and validates a protected DACL. The helper
    fails closed on an unsafe existing directory; this adapter must not repair
    or bypass that check.
    """
    if os.name == "nt":
        from quotemem.core.platform_files import ensure_private_directory

        # The native helper creates exactly one private directory. Callers can
        # pass a nested authority path, so create any missing ordinary parents
        # first and leave the private-DACL check (and its fail-closed error)
        # solely on the authority leaf.
        root.parent.mkdir(parents=True, exist_ok=True)
        ensure_private_directory(root)
    else:
        root.mkdir(parents=True, exist_ok=True, mode=0o700)


class _Row:
    """Expose positional and keyed columns to Team's storage queries."""

    def __init__(self, row):
        self._row = row

    def keys(self):
        return self._row._mapping.keys()

    def __getitem__(self, key):
        return self._row._mapping[key] if isinstance(key, str) else self._row[key]

    def __iter__(self):
        return iter(self._row)

    def __len__(self):
        return len(self._row)


class _Result:
    def __init__(self, result):
        self._result = result

    @property
    def rowcount(self):
        return self._result.rowcount

    @property
    def lastrowid(self):
        return self._result.lastrowid

    def fetchone(self):
        row = self._result.fetchone()
        return None if row is None else _Row(row)

    def __iter__(self):
        return (_Row(row) for row in self._result)

    def fetchall(self):
        return list(self)


class _Transaction:
    def __init__(self, connection):
        self._connection = connection

    def execute(self, statement, parameters=()):
        return _Result(self._connection.exec_driver_sql(statement, parameters))

    def executemany(self, statement, parameters):
        if parameters:
            return _Result(self._connection.exec_driver_sql(statement, list(parameters)))
        return None

    def commit(self):
        self._connection.commit()

    def rollback(self):
        self._connection.rollback()


class HeavenBaseAuthority:
    """Hold the exact QuoteMem runtime and its sole writable memory database."""

    def __init__(self, root):
        from quotemem.store.hb_runtime import open_runtime

        self.root = Path(root).resolve()
        _ensure_private_root(self.root)
        marker = self.root / MARKER
        if marker.is_symlink():
            raise RuntimeError("Not a recognized Team HeavenBase workspace")
        if marker.exists():
            if not marker.is_file() or marker.read_text(encoding="utf-8") != FORMAT:
                raise RuntimeError("Not a recognized Team HeavenBase workspace")
        else:
            if any(self.root.iterdir()):
                raise RuntimeError("Not a recognized Team HeavenBase workspace")
            # The recognized marker distinguishes a deliberately initialized
            # workspace from existing files the service must never alter.
            mark_workspace(self.root)
        self._runtime = open_runtime(self.root, "quotemem-team")
        try:
            self._engine = self._runtime.workspace.backends.get("main").db.engine
        except BaseException:
            self._runtime.close()
            raise

    def close(self):
        self._runtime.close()

    @contextmanager
    def connection(self, *, timeout=5):
        from sqlalchemy.exc import DBAPIError

        try:
            with self._engine.connect() as connection:
                connection.exec_driver_sql(f"PRAGMA busy_timeout={max(0, round(timeout * 1000))}")
                connection.exec_driver_sql("PRAGMA foreign_keys=ON")
                connection.exec_driver_sql("PRAGMA recursive_triggers=ON")
                yield _Transaction(connection)
        except DBAPIError as error:
            # Preserve the driver's typed error for Team's existing lock handling.
            raise error.orig from None

    @contextmanager
    def transaction(self, *, write=False, timeout=5):
        with self.connection(timeout=timeout) as db:
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            try:
                yield db
                db.commit()
            except BaseException:
                db.rollback()
                raise
