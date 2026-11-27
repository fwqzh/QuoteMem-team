"""Transactional workspace storage and deterministic context selection."""

import json
import re
import secrets
import sqlite3
import time
from contextlib import contextmanager
from hashlib import sha256
from uuid import uuid4

from . import journal
from .migrations import migrate
from .search import rank, selected_cutoff, terms
from .visibility import BLOCKED_TASKS, permits_derivation, role_scope, scoped, visible


class Problem(Exception):
    def __init__(self, status, code):
        self.status = status
        self.code = code


def text(value, limit):
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise Problem(422, "invalid_input")
    try:
        value.encode("utf-8")
    except UnicodeError:
        raise Problem(422, "invalid_input") from None
    return value


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False, separators=(",", ":"))


def digest(value):
    return sha256(encode(value).encode()).hexdigest()


def context_memory(row):
    item = dict(row)
    item.pop("scope")
    applicability = item.pop("applicability")
    limitations = item.pop("limitations")
    if applicability is not None:
        item["lesson"] = {"applicability": applicability, "limitations": limitations}
    return item


SCHEMA = """
CREATE TABLE IF NOT EXISTS members(
    workspace TEXT, principal TEXT, token_hash TEXT UNIQUE, role TEXT NOT NULL,
    PRIMARY KEY(workspace, principal)
);
CREATE TABLE IF NOT EXISTS evidence(
    id TEXT PRIMARY KEY, workspace TEXT NOT NULL, owner TEXT NOT NULL,
    scope TEXT NOT NULL, quote TEXT NOT NULL, source TEXT NOT NULL,
    withdrawn INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS memories(
    id TEXT PRIMARY KEY, workspace TEXT NOT NULL, owner TEXT NOT NULL,
    scope TEXT NOT NULL, key TEXT NOT NULL, current TEXT,
    UNIQUE(workspace, key, scope, owner)
);
CREATE TABLE IF NOT EXISTS versions(
    id TEXT PRIMARY KEY, memory_id TEXT NOT NULL REFERENCES memories(id),
    assertion TEXT NOT NULL, evidence_id TEXT NOT NULL REFERENCES evidence(id),
    author TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS retired_task_memory(
    revision_id TEXT PRIMARY KEY REFERENCES versions(id)
);
CREATE TABLE IF NOT EXISTS version_task_origins(
    revision_id TEXT PRIMARY KEY REFERENCES versions(id),
    workspace TEXT NOT NULL, task_id TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS version_dependencies(
    child TEXT NOT NULL REFERENCES versions(id), parent TEXT NOT NULL REFERENCES versions(id),
    PRIMARY KEY(child,parent)
);
CREATE INDEX IF NOT EXISTS version_dependencies_parent ON version_dependencies(parent);
CREATE TABLE IF NOT EXISTS operations(
    workspace TEXT NOT NULL, owner TEXT NOT NULL, route TEXT NOT NULL, id TEXT NOT NULL,
    fingerprint TEXT NOT NULL, result TEXT NOT NULL, PRIMARY KEY(workspace,owner,route,id)
);
CREATE INDEX IF NOT EXISTS memories_workspace ON memories(workspace, scope, owner);
CREATE TABLE IF NOT EXISTS contexts(
    id TEXT PRIMARY KEY, workspace TEXT NOT NULL, owner TEXT NOT NULL,
    query TEXT NOT NULL, budget INTEGER NOT NULL, generation INTEGER NOT NULL,
    fingerprint TEXT NOT NULL, revision_ids TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS context_expiry(
    id TEXT PRIMARY KEY REFERENCES contexts(id) ON DELETE CASCADE, expires_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS context_expiry_time ON context_expiry(expires_at);
"""


SOURCE_AUDIENCE = visible("e", scope="m.scope", owner="m.owner", private="m.scope='private'")
UNREADABLE_SOURCE = f"e.withdrawn=1 OR NOT {SOURCE_AUDIENCE}"

INACCESSIBLE_REVISIONS = BLOCKED_TASKS + f""", invalid(id) AS (
    SELECT v.id FROM versions v JOIN memories m ON m.id=v.memory_id
    JOIN evidence e ON e.id=v.evidence_id
    WHERE m.workspace=:workspace
      AND ({UNREADABLE_SOURCE})
    UNION
    SELECT o.revision_id FROM version_task_origins o JOIN blocked_tasks b ON b.id=o.task_id
    WHERE o.workspace=:workspace
    UNION
    SELECT d.child FROM version_dependencies d JOIN invalid i ON d.parent=i.id
)
"""
INVALID_REVISIONS = BLOCKED_TASKS + f""", invalid(id) AS (
    SELECT v.id FROM versions v JOIN memories m ON m.id=v.memory_id
    JOIN evidence e ON e.id=v.evidence_id
    WHERE m.workspace=:workspace AND (v.id<>m.current OR {UNREADABLE_SOURCE})
    UNION
    SELECT o.revision_id FROM version_task_origins o JOIN blocked_tasks b ON b.id=o.task_id
    WHERE o.workspace=:workspace
    UNION
    SELECT r.revision_id FROM retired_task_memory r JOIN versions v ON v.id=r.revision_id
    JOIN memories m ON m.id=v.memory_id WHERE m.workspace=:workspace
    UNION
    SELECT d.child FROM version_dependencies d JOIN invalid i ON d.parent=i.id
)
"""


class Store:
    def __init__(self, path):
        self.path = path
        from .legacy_rooms import upgrade as upgrade_rooms
        from .lessons import SCHEMA as LESSON_SCHEMA
        from .publications import SCHEMA as PUBLICATION_SCHEMA
        from .quotemem import SCHEMA as QUOTEMEM_SCHEMA
        from .rooms import SCHEMA as ROOM_SCHEMA
        from .verification import SCHEMA as VERIFICATION_SCHEMA
        from .workspace import SCHEMA as WORKSPACE_SCHEMA

        db = sqlite3.connect(path, timeout=5, isolation_level=None)
        db.row_factory = sqlite3.Row
        try:
            db.execute("PRAGMA foreign_keys=ON")
            migrate(db, SCHEMA + WORKSPACE_SCHEMA + journal.SCHEMA
                    + QUOTEMEM_SCHEMA + VERIFICATION_SCHEMA + LESSON_SCHEMA,
                    ROOM_SCHEMA + PUBLICATION_SCHEMA, upgrade_rooms)
            db.execute("PRAGMA journal_mode=WAL")
        finally:
            db.close()

    @contextmanager
    def transaction(self, *, write=False, timeout=5):
        db = sqlite3.connect(self.path, timeout=timeout, isolation_level=None)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        try:
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    def member(self, workspace, principal, role):
        from .rooms import bootstrap_team

        if not isinstance(role, str) or not re.fullmatch(r"[a-z][a-z0-9_-]{0,31}", role):
            raise Problem(422, "invalid_role")
        with self.transaction(write=True) as db:
            db.execute(
                "INSERT INTO members VALUES (?,?,?) "
                "ON CONFLICT(workspace,principal) DO UPDATE SET role=excluded.role",
                (workspace, principal, role),
            )
            bootstrap_team(db, workspace, principal)
            self.revoke_credentials(db, workspace, principal)
            return self.issue_credential(db, workspace, principal, "primary")["token"]

    def revoke_member(self, workspace, principal):
        with self.transaction(write=True) as db:
            return self.revoke_credentials(db, workspace, principal)

    @staticmethod
    def revoke_credentials(db, workspace, principal):
        return bool(db.execute(
            "UPDATE credentials SET revoked_at=? "
            "WHERE workspace=? AND principal=? AND revoked_at IS NULL",
            (time.time(), workspace, principal),
        ).rowcount)

    @staticmethod
    def issue_credential(db, workspace, principal, label):
        principal, label = text(principal, 120), text(label, 120)
        if db.execute("SELECT 1 FROM members WHERE workspace=? AND principal=?",
                      (workspace, principal)).fetchone() is None:
            raise Problem(404, "not_found")
        ref = uuid4().hex
        token = secrets.token_urlsafe(32)
        db.execute(
            "INSERT INTO credentials(id,token_hash,workspace,principal,label,created_at) VALUES (?,?,?,?,?,?)",
            (ref, sha256(token.encode()).hexdigest(), workspace, principal, label, time.time()),
        )
        return {"credential_id": ref, "principal": principal, "label": label, "token": token}

    @staticmethod
    def revoke_credential(db, workspace, ref):
        ref = text(ref, 64)
        found = db.execute(
            "UPDATE credentials SET revoked_at=coalesce(revoked_at,?) WHERE workspace=? AND id=?",
            (time.time(), workspace, ref),
        ).rowcount
        if not found:
            raise Problem(404, "not_found")
        return {"credential_id": ref, "revoked": True}

    @staticmethod
    def active_member(db, workspace, principal):
        return db.execute(
            "SELECT m.workspace,m.principal,m.role FROM members m "
            "WHERE m.workspace=? AND m.principal=? AND EXISTS ("
            "SELECT 1 FROM credentials c WHERE c.workspace=m.workspace AND c.principal=m.principal "
            "AND c.revoked_at IS NULL)",
            (workspace, principal),
        ).fetchone()

    @classmethod
    def local_actor(cls, db, workspace, principal):
        actor = cls.active_member(db, workspace, principal)
        if actor is None:
            raise Problem(404, "member_not_found")
        return actor

    @staticmethod
    def prune_contexts(db):
        return db.execute("DELETE FROM contexts WHERE id IN "
                          "(SELECT id FROM context_expiry WHERE expires_at<=?)", (time.time(),)).rowcount

    @staticmethod
    def authenticate(db, workspace, authorization):
        if not authorization or not authorization.startswith("Bearer "):
            raise Problem(401, "unauthorized")
        token_hash = sha256(authorization[7:].encode()).hexdigest()
        actor = db.execute(
            "SELECT m.workspace,m.principal,m.role FROM credentials c JOIN members m "
            "ON m.workspace=c.workspace AND m.principal=c.principal "
            "WHERE c.workspace=? AND c.token_hash=? AND c.revoked_at IS NULL",
            (workspace, token_hash),
        ).fetchone()
        if actor is None:
            raise Problem(401, "unauthorized")
        return actor

    @staticmethod
    def evidence(db, actor, body):
        quote = text(body.get("quote"), 4000)
        source = text(body.get("source"), 1024)
        scope = body.get("scope", "private")
        if scope not in ("private", "team", role_scope(actor)):
            raise Problem(422, "invalid_scope")
        ref = uuid4().hex
        db.execute(
            "INSERT INTO evidence(id,workspace,owner,scope,quote,source) VALUES (?,?,?,?,?,?)",
            (ref, actor["workspace"], actor["principal"], scope, quote, source),
        )
        return {"evidence_id": ref}

    @staticmethod
    def read_evidence(db, actor, evidence_id, *, owner_only=False):
        row = db.execute(
            "SELECT e.id AS evidence_id,e.scope,e.quote,e.source,b.memory_id,b.revision_id,b.quote_index,"
            "ep.provenance FROM evidence e JOIN evidence_provenance ep ON ep.evidence_id=e.id "
            "LEFT JOIN quotemem_bindings b ON b.evidence_id=e.id "
            "WHERE e.workspace=:workspace AND e.id=:id AND e.withdrawn=0 AND "
            + visible("e", legacy=True, owner_only=owner_only),
            {**scoped(actor), "id": evidence_id},
        ).fetchone()
        if row is None:
            raise Problem(404, "not_found")
        result = {name: row[name] for name in ("evidence_id", "scope", "quote", "source")}
        if row["memory_id"] is None:
            result["provenance"] = {"kind": "declared", "status": row["provenance"]}
        else:
            result["provenance"] = {"kind": "quotemem", "status": row["provenance"], "memory_id": row["memory_id"],
                                    "revision_id": row["revision_id"], "quote_index": row["quote_index"]}
        return result

    @staticmethod
    def history(db, actor, memory_id):
        parent = db.execute(
            "SELECT m.key,m.current FROM memories m WHERE m.workspace=:workspace AND m.id=:id "
            "AND m.scope='private' AND " + visible("m"), {**scoped(actor), "id": memory_id},
        ).fetchone()
        if parent is None:
            raise Problem(404, "not_found")
        versions = [dict(row) for row in db.execute(
            INACCESSIBLE_REVISIONS +
            "SELECT v.id AS revision_id,v.assertion,v.author,v.evidence_id "
            "FROM versions v WHERE v.memory_id=:memory_id AND v.id NOT IN (SELECT id FROM invalid) "
            "ORDER BY v.rowid DESC LIMIT 100",
            {"workspace": actor["workspace"], "memory_id": memory_id},
        )]
        if not versions:
            raise Problem(404, "not_found")
        return {"memory_id": memory_id, "key": parent["key"], "versions": versions}

    @staticmethod
    def authorized_revision(db, actor, revision):
        row = db.execute(
            INACCESSIBLE_REVISIONS +
            "SELECT m.scope,m.owner FROM versions v JOIN memories m ON m.id=v.memory_id "
            "WHERE m.workspace=:workspace AND v.id=:revision AND " + visible("m", legacy=True) +
            " AND v.id NOT IN (SELECT id FROM invalid)",
            {**scoped(actor), "revision": revision},
        ).fetchone()
        if row is None:
            raise Problem(404, "not_found")
        return row

    @classmethod
    def restrict_evidence(cls, db, actor, evidence_id):
        cls.require_evidence_owner(db, actor, evidence_id)
        db.execute("UPDATE evidence SET scope='private' WHERE id=?", (evidence_id,))
        return {"evidence_id": evidence_id, "scope": "private"}

    @staticmethod
    def require_evidence_owner(db, actor, evidence_id):
        row = db.execute(
            "SELECT e.owner,e.scope FROM evidence e WHERE e.workspace=:workspace AND e.id=:id "
            "AND (e.owner=:owner OR " + visible("e", legacy=True) + ")",
            {**scoped(actor), "id": evidence_id},
        ).fetchone()
        if not row or not (
            (row["owner"] == actor["principal"] and row["scope"] in ("private", "team", role_scope(actor)))
            or (row["scope"] != "private" and actor["role"] == "admin")
        ):
            raise Problem(404, "not_found")

    @classmethod
    def withdraw(cls, db, actor, evidence_id):
        cls.require_evidence_owner(db, actor, evidence_id)
        db.execute("UPDATE evidence SET withdrawn=1 WHERE id=?", (evidence_id,))
        return {"evidence_id": evidence_id, "withdrawn": True}

    @staticmethod
    def require_live_publications(db, actor, revisions):
        arguments = {f"id{i}": value for i, value in enumerate(revisions)}
        placeholders = ",".join(f":{key}" for key in arguments)
        if db.execute(
            INVALID_REVISIONS + f"SELECT 1 FROM invalid WHERE id IN ({placeholders}) LIMIT 1",
            {**arguments, "workspace": actor["workspace"]},
        ).fetchone():
            raise Problem(409, "dependency_replaced_by_write")

    @staticmethod
    def publish(db, actor, body, *, owner_evidence=False):
        key = text(body.get("key"), 120)
        assertion = text(body.get("assertion"), 4000)
        lesson = body.get("lesson")
        if lesson is not None:
            from .lessons import validate

            lesson = validate(lesson)
        evidence_id = text(body.get("evidence_id"), 64)
        scope = body.get("scope", "private")
        if scope not in ("private", "team", role_scope(actor)):
            raise Problem(422, "invalid_scope")
        source_access = visible("e", owner_only=owner_evidence, legacy=True)
        evidence = db.execute(
            "SELECT e.scope FROM evidence e WHERE e.workspace=:workspace AND e.id=:id AND e.withdrawn=0 "
            "AND (e.owner=:owner OR " + source_access + ")",
            {**scoped(actor), "id": evidence_id},
        ).fetchone()
        if not evidence:
            raise Problem(404, "not_found")
        if not permits_derivation(scope, evidence["scope"]):
            raise Problem(422, "private_evidence" if evidence["scope"] == "private" else "restricted_evidence")
        owner = actor["principal"] if scope == "private" else ""
        current = db.execute(
            "SELECT id,current FROM memories WHERE workspace=? AND key=? AND scope=? AND owner=?",
            (actor["workspace"], key, scope, owner),
        ).fetchone()
        expected = body.get("expected_revision_id")
        if expected is not None:
            text(expected, 64)
        dependencies = body.get("depends_on", [])
        if not isinstance(dependencies, list) or len(dependencies) > 32:
            raise Problem(422, "invalid_dependencies")
        dependencies = set(text(dep, 64) for dep in dependencies)
        for dep in dependencies:
            parent = db.execute(
                INVALID_REVISIONS
                + "SELECT m.id,m.scope FROM versions v JOIN memories m ON m.id=v.memory_id "
                "WHERE m.workspace=:workspace AND v.id=:dep AND " + visible("m", legacy=True) +
                " AND v.id NOT IN (SELECT id FROM invalid)",
                {**scoped(actor), "dep": dep},
            ).fetchone()
            if parent is None:
                raise Problem(409, "dependency_unavailable")
            if not permits_derivation(scope, parent["scope"]):
                raise Problem(422, "private_dependency" if parent["scope"] == "private" else "restricted_dependency")
        if (current and current["current"] != expected) or (not current and expected is not None):
            raise Problem(409, "revision_conflict")
        if current:
            author = db.execute("SELECT author FROM versions WHERE id=?", (expected,)).fetchone()
            if author["author"] != actor["principal"] and actor["role"] != "admin":
                raise Problem(403, "replacement_denied")
        memory_id = current["id"] if current else uuid4().hex
        revision = uuid4().hex
        if not current:
            db.execute(
                "INSERT INTO memories(id,workspace,owner,scope,key) VALUES (?,?,?,?,?)",
                (memory_id, actor["workspace"], owner, scope, key),
            )
        db.execute(
            "INSERT INTO versions VALUES (?,?,?,?,?)",
            (revision, memory_id, assertion, evidence_id, actor["principal"]),
        )
        db.executemany(
            "INSERT INTO version_dependencies VALUES (?,?)",
            [(revision, dep) for dep in sorted(dependencies)],
        )
        if lesson is not None:
            db.execute("INSERT INTO lesson_specs VALUES (?,?,?)", (revision, *lesson))
        db.execute("UPDATE memories SET current=? WHERE id=?", (revision, memory_id))
        # A replacement can invalidate one of its own prerequisites through
        # the old head. Independent publications already checked their source
        # under the same write transaction, so they need no graph traversal.
        if current and dependencies:
            Store.require_live_publications(db, actor, [revision])
        return {"memory_id": memory_id, "revision_id": revision}

    @staticmethod
    def select(db, actor, query, budget, task_id=None, max_items=None, required_keys=()):
        from .publications import current_items

        audience = "m.scope='private' AND " + visible("m")
        if task_id is not None:
            audience = (
                f"({audience}) OR (m.scope<>'private' AND {visible('m', legacy=True)} AND EXISTS ("
                "SELECT 1 FROM version_task_origins o WHERE o.workspace=m.workspace "
                "AND o.revision_id=v.id AND o.task_id=:task_id) AND NOT EXISTS ("
                "SELECT 1 FROM legacy_room_versions legacy WHERE legacy.version_id=v.id))"
            )
        rows = db.execute(
            INVALID_REVISIONS +
            "SELECT m.id AS memory_id,m.key,m.scope,v.id AS revision_id,v.assertion,"
            "e.id AS evidence_id,e.quote,e.source,l.applicability,l.limitations FROM memories m "
            "JOIN versions v ON v.id=m.current JOIN evidence e ON e.id=v.evidence_id "
            "LEFT JOIN lesson_specs l ON l.revision_id=v.id "
            f"WHERE m.workspace=:workspace AND ({audience}) "
            "AND v.id NOT IN (SELECT id FROM invalid)",
            {**scoped(actor), "task_id": task_id},
        )
        query_terms = terms(query)
        required = {
            key: {"kind": "required_key", "key": key, "state": "unavailable",
                  "revision_id": f"required:{digest(key)}:unavailable"}
            for key in required_keys
        }
        ranked = []
        for row in rows:
            position = rank(query_terms, row["key"], row["memory_id"], row["assertion"])
            if position is not None:
                ranked.append((position, row["revision_id"], row))
        for item, default_team in current_items(db, actor):
            if default_team and item["key"] in required:
                required[item["key"]] = {**item, "kind": "required_memory"}
                continue
            position = rank(query_terms, item["key"], item["publication_id"], item["assertion"])
            if position is not None:
                ranked.append((position, item["revision_id"], item))
        items = []
        if task_id is not None:
            from .workspace import task_context
            items = task_context(db, actor, task_id)
        items.extend(required.values())
        remaining = budget - len(encode(items).encode())
        if remaining < 0:
            code = "task_context_exceeds_budget" if task_id else "required_context_exceeds_budget"
            raise Problem(422, code)
        selected = 0
        for _, _, row in sorted(ranked):
            item = row if "publication_id" in row.keys() else context_memory(row)
            if "publication_id" not in item and row["scope"] != "private":
                item.update(kind="task_note", task_id=task_id)
            size = len(encode(item).encode()) + bool(items)
            if size <= remaining:
                items.append(item)
                remaining -= size
                selected += 1
                if selected == max_items:
                    break
        return items

    @classmethod
    def build(cls, db, actor, body):
        query = text(body.get("query"), 2000)
        budget = body.get("budget_bytes", 4096)
        if type(budget) is not int or not 2 <= budget <= 65536:
            raise Problem(422, "invalid_budget")
        retention = body.get("ttl_seconds", 86400)
        if type(retention) is not int or not 1 <= retention <= 86400:
            raise Problem(422, "invalid_context_ttl")
        ref = uuid4().hex
        task_id = body.get("task_id")
        if task_id is not None:
            task_id = text(task_id, 64)
        limit = body.get("max_items")
        if limit is not None and (type(limit) is not int or not 1 <= limit <= 100):
            raise Problem(422, "invalid_item_limit")
        keys = body.get("required_keys", [])
        if not isinstance(keys, list) or len(keys) > 20:
            raise Problem(422, "invalid_required_keys")
        keys = list(dict.fromkeys(text(key, 120) for key in keys))
        items = cls.select(db, actor, query, budget, task_id, limit, keys)
        db.execute(
            "INSERT INTO contexts VALUES (?,?,?,?,?,?,?,?)",
            (ref, actor["workspace"], actor["principal"], query, budget, 1, digest(items),
             encode([item["revision_id"] for item in items])),
        )
        if task_id is not None:
            db.execute("INSERT INTO context_tasks VALUES (?,?)", (ref, task_id))
        if keys:
            db.execute("INSERT INTO context_required_keys VALUES (?,?)", (ref, encode(keys)))
        if limit is not None:
            db.execute("INSERT INTO context_rank_limits VALUES (?,?,?)",
                       (ref, limit, encode(selected_cutoff(query, items, limit))))
        expires = time.time() + retention
        db.execute("INSERT INTO context_expiry VALUES (?,?)", (ref, expires))
        db.execute("INSERT INTO context_roles VALUES (?,?)", (ref, actor["role"]))
        journal.record_check(db, ref, journal.watermark(db, actor["workspace"]))
        return {"context_id": ref, "generation": 1, "items": items, "expires_at": expires}

    @classmethod
    def check(cls, db, actor, ref, body, *, refresh):
        context = db.execute(
            "SELECT c.*,r.role AS context_role FROM contexts c LEFT JOIN context_roles r ON r.id=c.id "
            "WHERE c.id=? AND c.workspace=? AND c.owner=?",
            (ref, actor["workspace"], actor["principal"]),
        ).fetchone()
        if not context:
            raise Problem(404, "not_found")
        saved_role = context["context_role"]
        if saved_role is not None and saved_role != actor["role"]:
            raise Problem(410, "context_role_changed")
        expiry = db.execute("SELECT expires_at FROM context_expiry WHERE id=?", (ref,)).fetchone()
        if expiry is not None and expiry["expires_at"] <= time.time():
            raise Problem(410, "context_expired")
        generation = body.get("generation")
        if type(generation) is not int or generation != context["generation"]:
            raise Problem(409, "generation_conflict")
        task = db.execute("SELECT task_id FROM context_tasks WHERE id=?", (ref,)).fetchone()
        task_id = task["task_id"] if task else None
        ranking = db.execute(
            "SELECT max_items,cutoff FROM context_rank_limits WHERE context_id=?", (ref,)
        ).fetchone()
        limit = ranking["max_items"] if ranking else None
        saved_cutoff = json.loads(ranking["cutoff"]) if ranking else None
        cutoff = tuple(saved_cutoff) if saved_cutoff is not None else None
        key_row = db.execute(
            "SELECT keys FROM context_required_keys WHERE context_id=?", (ref,)
        ).fetchone()
        required_keys = json.loads(key_row["keys"]) if key_row else []
        previous_order = json.loads(context["revision_ids"])
        previous = set(previous_order)
        if saved_role is not None and not journal.needs_selection(
            db, actor, ref, task_id, context["query"], previous, cutoff, required_keys,
        ):
            if not refresh:
                return {"context_id": ref, "generation": generation, "status": "valid"}
            journal.record_check(db, ref, journal.watermark(db, actor["workspace"]))
            return {"context_id": ref, "base_generation": generation, "generation": generation,
                    "remove": [], "upsert": [], "order": previous_order}
        items = cls.select(db, actor, context["query"], context["budget"], task_id, limit, required_keys)
        fingerprint = digest(items)
        changed = fingerprint != context["fingerprint"]
        if not refresh:
            return {"context_id": ref, "generation": generation,
                    "status": "refresh_required" if changed else "valid"}
        revisions = [item["revision_id"] for item in items]
        if changed:
            db.execute(
                "UPDATE contexts SET generation=?,fingerprint=?,revision_ids=? WHERE id=?",
                (generation + 1, fingerprint, encode(revisions), ref),
            )
        if ranking is not None:
            db.execute("UPDATE context_rank_limits SET cutoff=? WHERE context_id=?",
                       (encode(selected_cutoff(context["query"], items, limit)), ref))
        if saved_role is None:
            db.execute("INSERT INTO context_roles VALUES (?,?)", (ref, actor["role"]))
        journal.record_check(db, ref, journal.watermark(db, actor["workspace"]))
        return {"context_id": ref, "base_generation": generation,
                "generation": generation + int(changed),
                "remove": sorted(previous - set(revisions)),
                "upsert": [item for item in items if item["revision_id"] not in previous],
                "order": revisions}

    def validate(self, workspace, authorization, ref, body):
        with self.transaction() as db:
            actor = self.authenticate(db, workspace, authorization)
            result = self.check(db, actor, ref, body, refresh=False)
            if result["status"] != "valid":
                return result
            sequence = journal.watermark(db, workspace)
            checked = db.execute("SELECT checked_through FROM context_checks WHERE context_id=?",
                                 (ref,)).fetchone()
            advance = checked is None or checked[0] < sequence
        if advance:
            self.persist_validation(actor, ref, result["generation"], sequence)
        return result

    def persist_validation(self, actor, ref, generation, sequence):
        # The caller verified this exact snapshot. The writer must not sample a
        # newer event sequence or attach the proof to a refreshed generation.
        try:
            with self.transaction(write=True, timeout=0.05) as db:
                context = db.execute(
                    "SELECT 1 FROM contexts c JOIN context_roles p ON p.id=c.id "
                    "JOIN members m ON m.workspace=c.workspace AND m.principal=c.owner "
                    "LEFT JOIN context_expiry e ON e.id=c.id "
                    "WHERE c.id=? AND c.workspace=? AND c.owner=? AND c.generation=? "
                    "AND p.role=? AND m.role=p.role AND (e.expires_at IS NULL OR e.expires_at>?)",
                    (ref, actor["workspace"], actor["principal"], generation, actor["role"], time.time()),
                ).fetchone()
                if context:
                    journal.record_check(db, ref, sequence)
        except sqlite3.OperationalError as error:
            if error.sqlite_errorcode & 0xff not in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
                raise
