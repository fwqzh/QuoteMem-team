"""Transactional workspace storage and deterministic context selection."""

import json
import logging
import re
import secrets
import sqlite3
import time
from hashlib import sha256
from itertools import chain, islice
from uuid import uuid4

from . import delivery, evidence_paths, journal, memory_index, rooms, semantic, sharing, team_evidence
from .migrations import migrate
from .search import rank, rank_score, selected_cutoff, terms
from .visibility import BLOCKED_TASKS, permits_derivation, readable_support_sql, role_scope, room_audience, scoped, visible_sql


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


def write_scope(db, actor, body):
    scope = body.get("scope", "private")
    audience = room_audience(scope)
    if audience:
        from .room_scope import RoomScope

        room, access = audience
        RoomScope(actor["workspace"], room, access).authorize(db, actor)
    elif scope not in ("private", "team", role_scope(actor)):
        raise Problem(422, "invalid_scope")
    return scope


def context_memory(row):
    item = dict(row)
    item.pop("scope")
    item.pop("semantic_vector", None)
    item.pop("lexical_score", None)
    for field in ("quote", "source"):
        if item[field] is None:
            del item[field]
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


UNREADABLE_SOURCE = "v.state='withdrawn' OR e.withdrawn=1 OR NOT " + readable_support_sql("m", "e")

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
    WHERE m.workspace=:workspace AND (v.id IS NOT m.current OR v.state<>'confirmed' OR {UNREADABLE_SOURCE})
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
    def __init__(self, authority_dir):
        from .heavenbase import BOOTSTRAP_TABLES, HeavenBaseAuthority

        self.authority = HeavenBaseAuthority(authority_dir)
        self.root = self.authority.root
        self.path = self.root / "memory.db"
        try:
            with self.authority.connection() as db:
                migrate(db, self.initial_schema(), system_tables=BOOTSTRAP_TABLES)
        except BaseException:
            self.close()
            raise

    @staticmethod
    def initial_schema():
        from .lessons import SCHEMA as LESSON_SCHEMA
        from .quotemem import SCHEMA as QUOTEMEM_SCHEMA
        from .verification import SCHEMA as VERIFICATION_SCHEMA
        from .workspace import SCHEMA as WORKSPACE_SCHEMA

        return SCHEMA + WORKSPACE_SCHEMA + journal.SCHEMA + QUOTEMEM_SCHEMA + VERIFICATION_SCHEMA + LESSON_SCHEMA

    def close(self):
        self.authority.close()

    def transaction(self, *, write=False, timeout=5):
        return self.authority.transaction(write=write, timeout=timeout)

    def member(self, workspace, principal, role):
        if not isinstance(role, str) or not re.fullmatch(r"[a-z][a-z0-9_-]{0,31}", role):
            raise Problem(422, "invalid_role")
        token = secrets.token_urlsafe(32)
        with self.transaction(write=True) as db:
            existing = db.execute("SELECT 1 FROM members WHERE workspace=? AND principal=?",
                                  (workspace, principal)).fetchone()
            db.execute(
                "INSERT INTO members VALUES (?, ?, ?, ?) "
                "ON CONFLICT(workspace,principal) DO UPDATE SET token_hash=excluded.token_hash,role=excluded.role",
                (workspace, principal, sha256(token.encode()).hexdigest(), role),
            )
            if existing is None:
                rooms.enroll_team(db, workspace, principal)
        return token

    def join(self, workspace, members):
        entries = []
        for member in members:
            principal, _, role = member.partition(":")
            if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}", principal):
                raise Problem(422, "invalid_principal")
            if not re.fullmatch(r"[a-z][a-z0-9_-]{0,31}", role):
                raise Problem(422, "invalid_role")
            entries.append((principal, role, secrets.token_urlsafe(32)))
        if len({entry[0] for entry in entries}) != len(entries):
            raise Problem(422, "duplicate_principal")
        with self.transaction(write=True) as db:
            for principal, role, token in entries:
                inserted = db.execute(
                    "INSERT INTO members VALUES (?,?,?,?) ON CONFLICT(workspace,principal) DO NOTHING",
                    (workspace, principal, sha256(token.encode()).hexdigest(), role),
                )
                if not inserted.rowcount:
                    raise Problem(409, "member_already_exists")
                rooms.enroll_team(db, workspace, principal)
        return entries

    def revoke_member(self, workspace, principal):
        with self.transaction(write=True) as db:
            revoked = db.execute(
                "UPDATE members SET token_hash=NULL "
                "WHERE workspace=? AND principal=? AND token_hash IS NOT NULL",
                (workspace, principal),
            ).rowcount
            db.execute("DELETE FROM actor_credentials WHERE workspace=? AND principal=?", (workspace, principal))
            return bool(revoked)

    def issue_credential(self, workspace, principal, kind, name):
        """Issue a named human or harness credential for one existing member."""
        if (kind not in ("agent", "human") or not isinstance(name, str)
                or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,63}", name)):
            raise Problem(422, "invalid_credential")
        token = secrets.token_urlsafe(32)
        with self.transaction(write=True) as db:
            self.local_actor(db, workspace, principal)
            db.execute(
                "INSERT INTO actor_credentials VALUES (?,?,?,?,?) "
                "ON CONFLICT(workspace,principal,kind,credential) DO UPDATE SET token_hash=excluded.token_hash",
                (workspace, principal, name, kind, sha256(token.encode()).hexdigest()),
            )
        return token

    @staticmethod
    def local_actor(db, workspace, principal):
        actor = db.execute(
            "SELECT workspace,principal,role,'local' AS credential,'human' AS credential_kind FROM members "
            "WHERE workspace=? AND principal=? AND token_hash IS NOT NULL",
            (workspace, principal),
        ).fetchone()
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
            "SELECT workspace,principal,role,'legacy' AS credential,'agent' AS credential_kind "
            "FROM members WHERE workspace=? AND token_hash=?",
            (workspace, token_hash),
        ).fetchone()
        if actor is None:
            actor = db.execute(
                "SELECT m.workspace,m.principal,m.role,c.credential,c.kind AS credential_kind "
                "FROM actor_credentials c JOIN members m USING(workspace,principal) "
                "WHERE c.workspace=? AND c.token_hash=? AND m.token_hash IS NOT NULL",
                (workspace, token_hash),
            ).fetchone()
        if actor is None:
            raise Problem(401, "unauthorized")
        return actor

    @staticmethod
    def evidence(db, actor, body):
        quote = text(body.get("quote"), 4000)
        source = text(body.get("source"), 1024)
        scope = write_scope(db, actor, body)
        mode = sharing.evidence_mode(body)
        if Store.requires_intake(db, actor, scope) and dict(actor).get("credential_kind") != "human":
            raise Problem(403, "human_evidence_scope_required")
        ref = uuid4().hex
        db.execute(
            "INSERT INTO evidence(id,workspace,owner,scope,quote,source,evidence_mode) VALUES (?,?,?,?,?,?,?)",
            (ref, actor["workspace"], actor["principal"], scope, quote, source, mode),
        )
        return {"evidence_id": ref}

    @staticmethod
    def read_evidence(db, actor, evidence_id):
        row = db.execute(
            INVALID_REVISIONS +
            "SELECT e.id AS evidence_id,e.scope,e.evidence_mode,"
            "CASE WHEN e.evidence_mode='quote' THEN e.quote END AS quote,"
            "CASE WHEN e.evidence_mode<>'attestation' THEN e.source END AS source,"
            "b.memory_id,b.revision_id,b.quote_index "
            "FROM evidence e LEFT JOIN quotemem_bindings b ON b.evidence_id=coalesce(e.source_evidence_id,e.id) "
            "WHERE e.workspace=:workspace AND e.id=:id AND e.withdrawn=0 AND " + visible_sql("e")
            + " AND " + sharing.copied_evidence_acl("e"),
            {**scoped(actor), "id": evidence_id},
        ).fetchone()
        if row is None:
            raise Problem(404, "not_found")
        result = {name: row[name] for name in ("evidence_id", "scope", "evidence_mode", "quote", "source")
                  if row[name] is not None}
        if row["memory_id"] is None:
            result["provenance"] = {"kind": "declared"}
        elif row["evidence_mode"] == "quote":
            result["provenance"] = {"kind": "quotemem", "memory_id": row["memory_id"],
                                    "revision_id": row["revision_id"], "quote_index": row["quote_index"]}
        else:
            result["provenance"] = {"kind": "quotemem"}
        if row["quote"] is not None:
            span = db.execute("SELECT source_id,quote_span FROM room_evidence_spans WHERE evidence_id=?",
                              (evidence_id,)).fetchone()
            if span is not None:
                result["citation"] = {"source_evidence_id": span["source_id"],
                                      "span": json.loads(span["quote_span"])}
        return result

    @staticmethod
    def history(db, actor, memory_id):
        parent = db.execute(
            "SELECT m.key,m.current FROM memories m WHERE m.workspace=:workspace AND m.id=:id AND "
            + visible_sql("m"), {**scoped(actor), "id": memory_id},
        ).fetchone()
        if parent is None:
            raise Problem(404, "not_found")
        versions = [dict(row) for row in db.execute(
            INACCESSIBLE_REVISIONS +
            "SELECT v.id AS revision_id,v.assertion,v.author,v.evidence_id,v.kind,v.state "
            "FROM versions v WHERE v.memory_id=:memory_id AND v.id NOT IN (SELECT id FROM invalid) "
            "AND " + sharing.revision_acl("v") + " "
            "ORDER BY v.rowid DESC LIMIT 100",
            {**scoped(actor), "memory_id": memory_id},
        )]
        if not versions:
            raise Problem(404, "not_found")
        return {"memory_id": memory_id, "key": parent["key"], "versions": versions}

    @staticmethod
    def state_view(db, actor, body):
        """Read the room's current state and logical revision intervals.

        The view is derived from the existing version heads and memory events;
        it is not an authority of its own. ``at_seq`` asks what was current at
        a sequence, and ``principal`` asks for that principal's latest belief.
        """
        room = rooms.room_id(body.get("room_id"))
        rooms.require_member(db, actor, room)
        key = body.get("key")
        if key is not None:
            key = text(key, 120)
        selected_keys = body.get("keys")
        if selected_keys is not None:
            if key is not None or not isinstance(selected_keys, list) or not 1 <= len(selected_keys) <= 20:
                raise Problem(422, "invalid_state_keys")
            selected_keys = list(dict.fromkeys(text(value, 120) for value in selected_keys))
        at = body.get("at_seq")
        if at is not None and (type(at) is not int or at < 0):
            raise Problem(422, "invalid_sequence")
        principal = body.get("principal")
        if principal is not None:
            principal = text(principal, 120)
        limit = body.get("limit", 100)
        if type(limit) is not int or not 1 <= limit <= 500:
            raise Problem(422, "invalid_limit")
        include_history = body.get("history", True)
        if type(include_history) is not bool:
            raise Problem(422, "invalid_history_flag")
        scope = f"room:{room}"
        arguments = {**scoped(actor), "scope": scope}
        key_filter = ""
        if key is not None:
            arguments["key"] = key
            key_filter = " AND m.key=:key"
        elif selected_keys is not None:
            arguments["state_keys"] = json.dumps(selected_keys)
            key_filter = " AND m.key IN (SELECT value FROM json_each(:state_keys))"
        heads = {row["key"]: row["current"] for row in db.execute(
            "SELECT m.key,m.current FROM memories m WHERE m.workspace=:workspace AND m.scope=:scope "
            "AND m.current IS NOT NULL AND " + visible_sql("m") + key_filter +
            " ORDER BY m.key LIMIT :limit", {**arguments, "limit": limit})}
        event_filter = ""
        if key is None and selected_keys is None and heads:
            arguments["keys"] = json.dumps(sorted(heads))
            event_filter = " AND h.key IN (SELECT value FROM json_each(:keys))"
        events = [dict(row) for row in db.execute(
            "SELECT h.seq,h.key,h.previous_revision,h.next_revision FROM memory_event_heads h "
            "JOIN versions v ON v.id=coalesce(h.next_revision,h.previous_revision) "
            "JOIN memories m ON m.id=v.memory_id WHERE m.workspace=:workspace AND m.scope=:scope "
            "AND " + visible_sql("m") + key_filter + event_filter + " ORDER BY h.seq", arguments)]
        revisions = {ref for event in events for ref in (event["previous_revision"], event["next_revision"]) if ref}
        revisions.update(ref for ref in heads.values() if ref)
        rows = {}
        if revisions:
            arguments["revisions"] = json.dumps(sorted(revisions))
            rows = {row["id"]: dict(row) for row in db.execute(
                INACCESSIBLE_REVISIONS +
                "SELECT v.id,v.assertion,v.kind,v.state,v.author,m.key,e.id AS evidence_id,e.source,"
                "e.evidence_mode,e.withdrawn,"
                "CASE WHEN e.evidence_mode='quote' AND e.withdrawn=0 THEN e.quote END AS quote "
                "FROM versions v JOIN memories m ON m.id=v.memory_id JOIN evidence e ON e.id=v.evidence_id "
                "WHERE v.id IN (SELECT value FROM json_each(:revisions)) AND m.workspace=:workspace "
                "AND " + visible_sql("m") + " AND " + sharing.revision_acl("v") +
                " AND v.id NOT IN (SELECT id FROM invalid)", arguments)}
        dependencies = {}
        if revisions:
            for row in db.execute(
                "SELECT d.child,d.parent FROM version_dependencies d "
                "JOIN versions pv ON pv.id=d.parent JOIN memories pm ON pm.id=pv.memory_id "
                "WHERE d.child IN (SELECT value FROM json_each(:revisions)) AND pm.workspace=:workspace "
                "AND " + visible_sql("pm") + " AND " + sharing.revision_acl("pv"), arguments):
                dependencies.setdefault(row["child"], []).append(row["parent"])
        from_seq, to_seq = {}, {}
        for event in events:
            if event["next_revision"]:
                from_seq[event["next_revision"]] = min(
                    from_seq.get(event["next_revision"], event["seq"]), event["seq"])
            if event["previous_revision"] and event["previous_revision"] != event["next_revision"]:
                to_seq[event["previous_revision"]] = min(
                    to_seq.get(event["previous_revision"], event["seq"]), event["seq"])
        grouped = {}
        for ref, row in rows.items():
            evidence = {"id": row["evidence_id"], "source": row["source"],
                        "evidence_mode": row["evidence_mode"]}
            if row["quote"] is not None:
                evidence["quote"] = row["quote"]
            grouped.setdefault(row["key"], []).append({
                "revision_id": ref, "assertion": row["assertion"], "kind": row["kind"],
                "state": row["state"], "author": row["author"],
                "valid_from_seq": from_seq.get(ref), "valid_to_seq": to_seq.get(ref),
                "current": heads.get(row["key"]) == ref, "dependencies": dependencies.get(ref, []),
                "evidence": evidence,
            })
        result = []
        for state_key, history in sorted(grouped.items()):
            history.sort(key=lambda item: (item["valid_from_seq"] or 0, item["revision_id"]), reverse=True)
            if principal is not None:
                authored = [item for item in history
                            if item["author"] == principal and item["state"] == "confirmed"]
                current = authored[0] if authored else None
            elif at is not None:
                valid = [item for item in history if item["state"] == "confirmed"
                         and (item["valid_from_seq"] or 0) <= at
                         and (item["valid_to_seq"] is None or item["valid_to_seq"] > at)]
                current = max(valid, key=lambda item: (item["valid_from_seq"] or 0, item["revision_id"])) \
                    if valid else None
            else:
                current = next((item for item in history if item["current"]), None)
            entry = {"key": state_key, "current": current}
            if include_history:
                entry["history"] = history
            result.append(entry)
        return {"room_id": room, "at_seq": at, "principal": principal, "states": result[:limit]}

    @staticmethod
    def authorized_revision(db, actor, revision):
        row = db.execute(
            INACCESSIBLE_REVISIONS +
            "SELECT m.scope,m.owner FROM versions v JOIN memories m ON m.id=v.memory_id "
            "WHERE m.workspace=:workspace AND v.id=:revision AND " + visible_sql("m") +
            " AND " + sharing.revision_acl("v") + " AND v.id NOT IN (SELECT id FROM invalid)",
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
            "SELECT e.owner,e.scope,e.withdrawn FROM evidence e WHERE e.workspace=:workspace AND e.id=:id "
            "AND (substr(e.scope,1,5)<>'room:' OR " + visible_sql("e") + ")",
            {**scoped(actor), "id": evidence_id},
        ).fetchone()
        if not row or not (
            (row["owner"] == actor["principal"] and (row["scope"] in ("private", "team", role_scope(actor))
                                                    or row["scope"].startswith("room:")))
            or (row["scope"] != "private" and actor["role"] == "admin")
        ):
            raise Problem(404, "not_found")
        return row

    @classmethod
    def withdraw(cls, db, actor, evidence_id, *, operation=None, reason="requested"):
        row = cls.require_evidence_owner(db, actor, evidence_id)
        return cls.retract_evidence(db, actor, evidence_id, row, operation=operation, reason=reason)

    @staticmethod
    def retract_evidence(db, actor, evidence_id, row, *, operation=None, reason="requested", local_operator=False):
        from . import receipts

        result = {"evidence_id": evidence_id, "withdrawn": True}
        if row["withdrawn"]:
            return {**result, **(receipts.replay(db, actor, "evidence", evidence_id, operation=operation,
                                                reason=reason, local_operator=local_operator) or {})}
        before = receipts.inaccessible(db, actor["workspace"])
        db.execute("UPDATE evidence SET withdrawn=1 WHERE id=?", (evidence_id,))
        return {**result, **receipts.start(db, actor, "evidence", evidence_id, row["scope"], row["owner"], before,
                                           operation=operation, reason=reason)}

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
    def publish(db, actor, body, *, propose_shared=False, managed_intake=False):
        key = text(body.get("key"), 120)
        lesson = body.get("lesson")
        if lesson is not None:
            from .lessons import validate

            lesson = validate(lesson)
        scope = write_scope(db, actor, body)
        if not managed_intake and Store.requires_intake(db, actor, scope):
            raise Problem(409, "room_intake_required")
        kind = body.get("kind", "observation")
        if kind not in ("observation", "decision"):
            raise Problem(422, "invalid_memory_kind")
        proposed = propose_shared and scope != "private"
        private_revision = body.get("source_revision_id")
        if private_revision is not None:
            if not proposed or "evidence_id" in body:
                raise Problem(422, "invalid_snapshot_source")
            evidence_id, original_assertion = sharing.copy_private_source(
                db, actor, text(private_revision, 64), scope, sharing.evidence_mode(body),
            )
            assertion = text(body.get("assertion", original_assertion), 4000)
        else:
            evidence_id = text(body.get("evidence_id"), 64)
            assertion = text(body.get("assertion"), 4000)
        evidence = db.execute(
            INVALID_REVISIONS +
            "SELECT e.scope,EXISTS(SELECT 1 FROM quotemem_bindings b "
            "WHERE b.evidence_id=coalesce(e.source_evidence_id,e.id)) AS verified "
            "FROM evidence e WHERE e.workspace=:workspace AND e.id=:id AND e.withdrawn=0 "
            "AND " + visible_sql("e") + " AND " + sharing.copied_evidence_acl("e"),
            {**scoped(actor), "id": evidence_id},
        ).fetchone()
        if not evidence:
            raise Problem(404, "not_found")
        if not permits_derivation(scope, evidence["scope"]):
            raise Problem(422, "private_evidence" if evidence["scope"] == "private" else "restricted_evidence")
        if proposed and not evidence["verified"] and body.get("allow_declared") is not True:
            raise Problem(422, "verified_evidence_required")
        owner = actor["principal"] if scope == "private" else ""
        current = db.execute(
            "SELECT id,current,head_epoch FROM memories WHERE workspace=? AND key=? AND scope=? AND owner=?",
            (actor["workspace"], key, scope, owner),
        ).fetchone()
        expected = body.get("expected_revision_id")
        if expected is not None:
            text(expected, 64)
        if proposed and current and current["current"] and db.execute(
            INVALID_REVISIONS + "SELECT 1 FROM invalid WHERE id=:id",
            {"workspace": actor["workspace"], "id": current["current"]},
        ).fetchone():
            memory_index.replace_head(db, current["id"], None)
            if expected == current["current"]:
                expected = None
            current = {"id": current["id"], "current": None, "head_epoch": current["head_epoch"] + 1}
        dependencies = body.get("depends_on", [])
        if not isinstance(dependencies, list) or len(dependencies) > 32:
            raise Problem(422, "invalid_dependencies")
        dependencies = set(text(dep, 64) for dep in dependencies)
        for dep in dependencies:
            parent = db.execute(
                INVALID_REVISIONS
                + "SELECT m.id,m.scope FROM versions v JOIN memories m ON m.id=v.memory_id "
                "WHERE m.workspace=:workspace AND v.id=:dep AND " + visible_sql("m") +
                " AND v.id NOT IN (SELECT id FROM invalid)",
                {**scoped(actor), "dep": dep},
            ).fetchone()
            if parent is None:
                raise Problem(409, "dependency_unavailable")
            if not permits_derivation(scope, parent["scope"]):
                raise Problem(422, "private_dependency" if parent["scope"] == "private" else "restricted_dependency")
        if (current and current["current"] != expected) or (not current and expected is not None):
            raise Problem(409, "revision_conflict")
        if current and expected is not None:
            author = db.execute("SELECT author FROM versions WHERE id=?", (expected,)).fetchone()
            if author["author"] != actor["principal"] and actor["role"] != "admin":
                raise Problem(403, "replacement_denied")
        memory_id = current["id"] if current else uuid4().hex
        head_epoch = current["head_epoch"] if current else 0
        revision = uuid4().hex
        if not current:
            db.execute(
                "INSERT INTO memories(id,workspace,owner,scope,key) VALUES (?,?,?,?,?)",
                (memory_id, actor["workspace"], owner, scope, key),
            )
        db.execute(
            "INSERT INTO versions(id,memory_id,assertion,evidence_id,author,kind,state,proposed_from,proposed_epoch) "
            "VALUES (?,?,?,?,?,?,?,?,?)",
            (revision, memory_id, assertion, evidence_id, actor["principal"], kind,
             "proposed" if proposed else "confirmed", expected if proposed else None,
             head_epoch if proposed else None),
        )
        db.executemany(
            "INSERT INTO version_dependencies VALUES (?,?)",
            [(revision, dep) for dep in sorted(dependencies)],
        )
        if lesson is not None:
            db.execute("INSERT INTO lesson_specs VALUES (?,?,?)", (revision, *lesson))
        if proposed:
            db.execute("INSERT INTO workspace_events(workspace,kind,scope,owner) VALUES (?,'memory_proposed','private',?)",
                       (actor["workspace"], actor["principal"]))
            return {"memory_id": memory_id, "revision_id": revision, "state": "proposed"}
        memory_index.replace_head(db, memory_id, revision)
        # A replacement can invalidate one of its own prerequisites through
        # the old head. Independent publications already checked their source
        # under the same write transaction, so they need no graph traversal.
        if current and dependencies:
            Store.require_live_publications(db, actor, [revision])
        return {"memory_id": memory_id, "revision_id": revision}

    @staticmethod
    def requires_intake(db, actor, scope):
        audience = room_audience(scope)
        if not audience:
            return False
        # A governed room remains governed after removing its last category.
        return db.execute(
            "SELECT 1 FROM position_versions WHERE workspace=? AND room_id=? AND subject='' "
            "AND state='approved' AND (json_array_length(profile,'$.categories')>0 "
            "OR json_extract(profile,'$.purpose')<>'' OR json_extract(profile,'$.collaboration')<>'') LIMIT 1",
            (actor["workspace"], audience[0]),
        ).fetchone() is not None

    @staticmethod
    def manage_version(db, actor, revision, *, confirm, operation=None, reason="requested"):
        from . import receipts

        row = db.execute(
            "SELECT v.state,v.author,v.proposed_from,v.proposed_epoch,m.current,m.head_epoch,m.scope,m.id AS memory_id FROM versions v "
            "JOIN memories m ON m.id=v.memory_id WHERE m.workspace=:workspace AND v.id=:id "
            "AND (v.author=:owner OR :is_admin) AND " + visible_sql("m"),
            {**scoped(actor), "id": revision},
        ).fetchone()
        if row is None:
            raise Problem(404, "not_found")
        if row["state"] == "withdrawn":
            existing = None if confirm else receipts.replay(db, actor, "revision", revision, operation=operation, reason=reason)
            if existing is None:
                raise Problem(404, "not_found")
            return {"memory_id": row["memory_id"], "revision_id": revision, "state": "withdrawn", **existing}
        receipt = {}
        if confirm:
            Store.authorized_revision(db, actor, revision)
            if row["state"] == "proposed":
                if Store.requires_intake(db, actor, row["scope"]):
                    raise Problem(409, "room_intake_required")
                if row["proposed_from"] != row["current"] or row["proposed_epoch"] != row["head_epoch"]:
                    raise Problem(409, "revision_conflict")
                db.execute("UPDATE versions SET state='confirmed' WHERE id=?", (revision,))
                memory_index.replace_head(db, row["memory_id"], revision)
                Store.require_live_publications(db, actor, [revision])
            state = "confirmed"
        else:
            before = receipts.inaccessible(db, actor["workspace"])
            memory_index.replace_head(db, row["memory_id"], None, current_only=revision)
            db.execute("UPDATE versions SET state='withdrawn' WHERE id=?", (revision,))
            db.execute("INSERT INTO workspace_events(workspace,kind,scope,owner) VALUES (?,'memory_withdrawn','private',?)",
                       (actor["workspace"], actor["principal"]))
            state = "withdrawn"
            receipt = receipts.start(db, actor, "revision", revision, row["scope"], row["author"], before,
                                     operation=operation, reason=reason)
        return {"memory_id": row["memory_id"], "revision_id": revision, "state": state, **receipt}

    @staticmethod
    def context_rows(db, arguments, candidates, vector_column=" ", vector_join=""):
        """Apply the same authoritative scope and lineage checks to every revision."""
        return db.execute(
            BLOCKED_TASKS + "," + candidates + """,
            lineage(root,id) AS (
                SELECT id,id FROM candidates
                UNION SELECT a.root,d.parent FROM lineage a JOIN version_dependencies d ON d.child=a.id
            ),
            invalid_roots(id) AS MATERIALIZED (
                SELECT a.root FROM lineage a
                LEFT JOIN versions v ON v.id=a.id
                LEFT JOIN memories m ON m.id=v.memory_id
                LEFT JOIN evidence e ON e.id=v.evidence_id
                LEFT JOIN retired_task_memory r ON r.revision_id=a.id
                LEFT JOIN version_task_origins o ON o.revision_id=a.id
                LEFT JOIN blocked_tasks b ON b.id=o.task_id
                WHERE m.workspace IS NOT :workspace OR e.id IS NULL OR v.id IS NOT m.current
                   OR v.state<>'confirmed' OR r.revision_id IS NOT NULL OR b.id IS NOT NULL OR
            """ + UNREADABLE_SOURCE + ")" +
            "SELECT m.id AS memory_id,m.key,m.scope,v.id AS revision_id,v.assertion,"
            "v.kind AS memory_kind,e.id AS evidence_id,e.evidence_mode,"
            "CASE WHEN e.evidence_mode='quote' THEN e.quote END AS quote,"
            "CASE WHEN e.evidence_mode<>'attestation' THEN e.source END AS source,"
            "EXISTS(SELECT 1 FROM quotemem_bindings b WHERE b.evidence_id="
            "coalesce(e.source_evidence_id,e.id)) AS evidence_verified,"
            "l.applicability,l.limitations" + vector_column + "FROM candidates c "
            "CROSS JOIN versions v ON v.id=c.id CROSS JOIN memories m ON m.id=v.memory_id AND m.current=v.id "
            "JOIN evidence e ON e.id=v.evidence_id LEFT JOIN lesson_specs l ON l.revision_id=v.id " + vector_join +
            "WHERE m.workspace=:workspace AND " + visible_sql("m") +
            " AND EXISTS(SELECT 1 FROM json_each(:partitions) permitted "
            "WHERE m.scope=json_extract(permitted.value,'$[0]') AND m.owner=json_extract(permitted.value,'$[1]'))" +
            " AND NOT EXISTS(SELECT 1 FROM invalid_roots WHERE id=c.id)",
            arguments,
        )

    @staticmethod
    def _ranked_room_rows(db, arguments, positions):
        # The projection is a hint only. Recheck the current revision, its entire
        # lineage and the caller's audience in this same snapshot before use.
        start, size = 0, 32
        while start < len(positions):
            page = positions[start:start + size]
            ids = [entry[2] for entry in page]
            rows = Store.context_rows(db, {**arguments, "page": encode(ids)},
                                      "candidates(id) AS (SELECT value FROM json_each(:page))")
            visible = {row["revision_id"]: row for row in rows}
            for _, _, ref, has_vector in page:
                if ref in visible:
                    yield visible[ref], has_vector
            start += size
            size = min(1024, size * 2)

    @staticmethod
    def _indexed_room_order(db, arguments, semantic_query):
        positions = semantic.ranked_room_ids(db, arguments, semantic_query)
        stream = Store._ranked_room_rows(db, arguments, positions)
        head = list(islice(stream, evidence_paths.SEED_LIMIT))
        # With no visible vector the exhaustive path may need lexical tie
        # breaks. Do not infer vector availability from the index alone.
        if not any(has_vector for _, has_vector in head):
            return None
        return (row for row, _ in chain(head, stream))

    @staticmethod
    def select(db, actor, query, budget, task_id=None, max_items=None, required_keys=(), shared_only=False,
               *, room=None, stats=None, semantic_query=None):
        query_terms = terms(query)
        if semantic_query is not None and semantic_query.space == semantic.ASYMMETRIC:
            query_terms -= semantic.STOP_WORDS
        arguments = {**scoped(actor), **memory_index.search_args(db, actor, room, query_terms, required_keys, shared_only)}
        coverage = memory_index.coverage(db, actor["workspace"])
        indexed_hybrid = semantic_query is not None and room is not None and coverage["ready"]
        indexed_lexical = semantic_query is None and coverage["ready"]
        candidates = memory_index.AUTHORITY_HEADS
        if indexed_hybrid:
            candidates = memory_index.HYBRID_MATCHES
            arguments["semantic_room"] = room
        elif indexed_lexical:
            candidates = memory_index.MATCHES
        vector_column = ",rv.vector AS semantic_vector " if semantic_query is not None else " "
        vector_join = ""
        if semantic_query is not None:
            arguments["semantic_space"] = semantic_query.space
            vector_join = "LEFT JOIN room_memory_vectors rv ON rv.revision_id=v.id AND rv.space=:semantic_space "
        if indexed_hybrid:
            vector_column += ",coalesce(kh.relevance,0) AS lexical_score "
            vector_join += "LEFT JOIN keyword_hits kh ON kh.id=v.id "
        elif indexed_lexical:
            vector_column += ",c.relevance AS lexical_score "
        if stats is not None:
            stats.update(coverage)
            stats["candidates"] = db.execute(
                "WITH " + candidates + " SELECT count(*) FROM candidates", arguments,
            ).fetchone()[0]
        # Room filters exclude team-wide required keys.
        fast = Store._indexed_room_order(db, arguments, semantic_query) if indexed_hybrid else None
        rows = () if fast is not None else Store.context_rows(db, arguments, candidates, vector_column, vector_join)
        required = {
            key: {"kind": "required_key", "key": key, "state": "unavailable",
                  "revision_id": f"required:{digest(key)}:unavailable"}
            for key in required_keys
        }
        ranked = []
        semantic_rows = []
        for row in rows:
            if row["scope"] == "team" and row["key"] in required:
                required[row["key"]] = {"kind": "required_memory", **context_memory(row)}
                continue
            decision = shared_only and room is None and row["memory_kind"] == "decision"
            if indexed_lexical or indexed_hybrid:
                position = rank_score(row["lexical_score"], row["key"], row["memory_id"], decision_fallback=decision)
            else:
                position = rank(query_terms, row["key"], row["memory_id"], row["assertion"], decision_fallback=decision)
            if position is not None:
                ranked.append((position, row))
            if semantic_query is not None and row["semantic_vector"] is not None:
                semantic_rows.append(row)
        items = []
        if task_id is not None:
            from .workspace import task_context
            items = task_context(db, actor, task_id)
        items.extend(required.values())
        remaining = budget - len(encode(items).encode())
        if remaining < 0:
            code = "task_context_exceeds_budget" if task_id else "required_context_exceeds_budget"
            raise Problem(422, code)
        if fast is not None:
            ordered = fast
        elif semantic_rows:
            ordered = iter(semantic.combined_order(ranked, semantic_rows, semantic_query))
        else:
            ordered = (row for _, row in sorted(ranked))
        hybrid = room is not None and (fast is not None or bool(semantic_rows))
        model = team_evidence.configured_model() if hybrid and max_items != 1 else None
        head = list(islice(ordered, team_evidence.ROOM_LIMIT if model else evidence_paths.SEED_LIMIT))
        if model:
            try:
                head = team_evidence.rank_visible(model, query, head)
            except Exception as exc:
                # Native ONNX backends have distinct exception hierarchies.
                # Never log the model input, exception text or retrieved records.
                logging.getLogger(__name__).warning("Room reranking failed (%s), keeping hybrid order",
                                                    type(exc).__name__)
        supports = {}
        if hybrid and max_items != 1:
            supports = evidence_paths.support_candidates(db, head)
        readable = {}
        if supports:
            identifiers = sorted({parent for parents in supports.values() for parent in parents})
            support_rows = Store.context_rows(
                db, {**arguments, "support_ids": encode(identifiers)},
                "candidates(id) AS (SELECT value FROM json_each(:support_ids))",
            )
            readable = {entry["revision_id"]: entry for entry in support_rows}

        emitted = {item["revision_id"] for item in items}
        selected = 0
        added_support = 0

        def append(row):
            nonlocal remaining, selected
            revision = row["revision_id"]
            if revision in emitted or (max_items is not None and selected >= max_items):
                return False
            item = context_memory(row)
            size = len(encode(item).encode()) + bool(items)
            if size > remaining:
                return False
            items.append(item)
            emitted.add(revision)
            remaining -= size
            selected += 1
            return True

        def append_supports(row):
            nonlocal added_support
            if added_support >= evidence_paths.SUPPORT_LIMIT:
                return
            for related in evidence_paths.for_hit(row["revision_id"], supports, readable):
                if append(related):
                    added_support += 1
                if added_support >= evidence_paths.SUPPORT_LIMIT:
                    break

        # Retain the best direct hits before including narrower supporting evidence.
        first_hits = [row for row in head[:2] if append(row)]
        for row in first_hits:
            append_supports(row)
        for row in chain(head[2:], ordered):
            if selected == max_items:
                break
            if append(row):
                append_supports(row)
        return items

    @classmethod
    def build(cls, db, actor, body, *, semantic_query=None):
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
        shared_only = body.get("shared_only", False)
        if type(shared_only) is not bool:
            raise Problem(422, "invalid_shared_selector")
        room = rooms.room_id(body["room_id"]) if "room_id" in body else None
        options = {"room": room} if room is not None else {}
        if semantic_query is not None:
            options["semantic_query"] = semantic_query
        items = cls.select(db, actor, query, budget, task_id, limit, keys, shared_only, **options)
        db.execute(
            "INSERT INTO contexts(id,workspace,owner,query,budget,generation,fingerprint,revision_ids,shared_only) "
            "VALUES (?,?,?,?,?,?,?,?,?)",
            (ref, actor["workspace"], actor["principal"], query, budget, 1, digest(items),
             encode([item["revision_id"] for item in items]), shared_only),
        )
        if room is not None:
            db.execute("INSERT INTO context_room_filters VALUES (?,?)", (ref, room))
        if semantic_query is not None:
            db.execute("INSERT INTO context_query_vectors(context_id,vector,space) VALUES (?,?,?)",
                       (ref, semantic_query.vector, semantic_query.space))
        if task_id is not None:
            db.execute("INSERT INTO context_tasks VALUES (?,?)", (ref, task_id))
        if keys:
            db.execute("INSERT INTO context_required_keys VALUES (?,?)", (ref, encode(keys)))
        if limit is not None:
            db.execute("INSERT INTO context_rank_limits VALUES (?,?,?)",
                       (ref, limit, encode(selected_cutoff(query, items, limit, shared_only)
                                           if semantic_query is None else None)))
        expires = time.time() + retention
        db.execute("INSERT INTO context_expiry VALUES (?,?)", (ref, expires))
        db.execute("INSERT INTO context_audience VALUES (?,?,?)",
                   (ref, actor["role"], digest(rooms.audience(db, actor))))
        journal.record_check(db, ref, journal.watermark(db, actor["workspace"]))
        delivery.record(db, actor, ref, 1, items)
        result = {"context_id": ref, "generation": 1, "items": items, "expires_at": expires}
        if semantic_query is not None:
            result["retrieval_mode"] = "hybrid"
        return result

    @classmethod
    def check(cls, db, actor, ref, body, *, refresh):
        context = db.execute(
            "SELECT c.*,r.role AS context_role,r.rooms AS context_rooms,q.vector AS query_vector,q.space AS query_space,"
            "k.checked_through FROM contexts c "
            "LEFT JOIN context_audience r ON r.id=c.id "
            "LEFT JOIN context_query_vectors q ON q.context_id=c.id "
            "LEFT JOIN context_checks k ON k.context_id=c.id "
            "WHERE c.id=? AND c.workspace=? AND c.owner=?",
            (ref, actor["workspace"], actor["principal"]),
        ).fetchone()
        if not context:
            raise Problem(404, "not_found")
        if (context["context_role"] != actor["role"]
                or context["context_rooms"] != digest(rooms.audience(db, actor))):
            raise Problem(410, "context_audience_changed")
        expiry = db.execute("SELECT expires_at FROM context_expiry WHERE id=?", (ref,)).fetchone()
        if expiry is not None and expiry["expires_at"] <= time.time():
            raise Problem(410, "context_expired")
        generation = body.get("generation")
        if type(generation) is not int or generation != context["generation"]:
            raise Problem(409, "generation_conflict")
        vector = context["query_vector"]
        sequence = journal.watermark(db, actor["workspace"]) if vector is not None else None
        if vector is not None and context["checked_through"] == sequence:
            if not refresh:
                return {"context_id": ref, "generation": generation, "status": "valid"}
            return {"context_id": ref, "base_generation": generation, "generation": generation,
                    "remove": [], "upsert": [], "order": json.loads(context["revision_ids"])}
        room_row = db.execute("SELECT room_id FROM context_room_filters WHERE context_id=?", (ref,)).fetchone()
        room = room_row[0] if room_row else None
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
        shared_only = bool(context["shared_only"])
        if vector is None and not journal.needs_selection(
            db, actor, ref, task_id, context["query"], previous, cutoff, required_keys, shared_only,
            decision_fallback=shared_only and room is None,
        ):
            if not refresh:
                return {"context_id": ref, "generation": generation, "status": "valid"}
            journal.record_check(db, ref, journal.watermark(db, actor["workspace"]))
            return {"context_id": ref, "base_generation": generation, "generation": generation,
                    "remove": [], "upsert": [], "order": previous_order}
        arguments = db, actor, context["query"], context["budget"], task_id, limit, required_keys, shared_only
        options = {"room": room} if room is not None else {}
        if vector is not None:
            options["semantic_query"] = semantic.Query(vector, context["query_space"])
        items = cls.select(*arguments, **options)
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
        if ranking is not None and vector is None:
            db.execute("UPDATE context_rank_limits SET cutoff=? WHERE context_id=?",
                       (encode(selected_cutoff(context["query"], items, limit, shared_only)), ref))
        journal.record_check(db, ref, sequence if sequence is not None else journal.watermark(db, actor["workspace"]))
        upsert = [item for item in items if item["revision_id"] not in previous]
        delivery.record(db, actor, ref, generation + int(changed), upsert)
        return {"context_id": ref, "base_generation": generation,
                "generation": generation + int(changed),
                "remove": sorted(previous - set(revisions)),
                "upsert": upsert,
                "order": revisions}

    def validate(self, workspace, authorization, ref, body):
        with self.transaction() as db:
            actor = self.authenticate(db, workspace, authorization)
            result = self.check(db, actor, ref, body, refresh=False)
            if result["status"] != "valid":
                return result
            sequence = journal.watermark(db, workspace)
            checked = db.execute("SELECT checked_through FROM context_checks WHERE context_id=?", (ref,)).fetchone()
        if checked is None or checked[0] < sequence:
            self.persist_validation(actor, ref, result["generation"], sequence)
        return result

    def persist_validation(self, actor, ref, generation, sequence):
        # Persist the verified read snapshot, never the writer's current watermark.
        try:
            with self.transaction(write=True, timeout=0.05) as db:
                context = db.execute(
                    "SELECT 1 FROM contexts c JOIN context_audience r ON r.id=c.id "
                    "JOIN members m ON m.workspace=c.workspace AND m.principal=c.owner "
                    "LEFT JOIN context_expiry e ON e.id=c.id WHERE c.id=? AND c.workspace=? "
                    "AND c.owner=? AND c.generation=? AND r.role=? AND r.rooms=? AND m.role=r.role "
                    "AND m.token_hash IS NOT NULL "
                    "AND (e.expires_at IS NULL OR e.expires_at>?)",
                    (ref, actor["workspace"], actor["principal"], generation, actor["role"],
                     digest(rooms.audience(db, actor)), time.time()),
                ).fetchone()
                if context:
                    journal.record_check(db, ref, sequence)
        except sqlite3.OperationalError as error:
            if error.sqlite_errorcode & 0xff not in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
                raise
