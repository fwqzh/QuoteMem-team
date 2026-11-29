"""Authoritative room membership and monotonic audience versions."""

import re

from . import positioning


ROOM_ID = re.compile(r"[a-z][a-z0-9_-]{0,31}")


MIGRATION = """
CREATE TABLE rooms(
    workspace TEXT NOT NULL, id TEXT NOT NULL, name TEXT NOT NULL,
    kind TEXT NOT NULL CHECK(kind IN ('team','project','external')),
    created_by TEXT NOT NULL, created_seq INTEGER NOT NULL,
    PRIMARY KEY(workspace,id), UNIQUE(workspace,name)
);
CREATE TABLE room_members(
    workspace TEXT NOT NULL, room_id TEXT NOT NULL, principal TEXT NOT NULL,
    role TEXT NOT NULL CHECK(role IN ('maintainer','member')),
    PRIMARY KEY(workspace,room_id,principal),
    FOREIGN KEY(workspace,room_id) REFERENCES rooms(workspace,id),
    FOREIGN KEY(workspace,principal) REFERENCES members(workspace,principal)
);
CREATE INDEX room_members_principal ON room_members(workspace,principal);
CREATE TABLE audience_versions(
    workspace TEXT NOT NULL, principal TEXT NOT NULL, sequence INTEGER NOT NULL,
    PRIMARY KEY(workspace,principal)
);
INSERT INTO workspace_events(workspace,kind,scope,owner)
SELECT workspace,'room_created','room:team',coalesce(
    min(CASE WHEN role='admin' AND token_hash IS NOT NULL THEN principal END),
    min(CASE WHEN token_hash IS NOT NULL THEN principal END),min(principal))
FROM members GROUP BY workspace;
INSERT INTO rooms(workspace,id,name,kind,created_by,created_seq)
SELECT workspace,'team','team','team',owner,seq FROM workspace_events
WHERE kind='room_created' AND scope='room:team';
INSERT INTO room_members(workspace,room_id,principal,role)
SELECT m.workspace,r.id,m.principal,CASE WHEN m.principal=r.created_by THEN 'maintainer' ELSE 'member' END
FROM members m JOIN rooms r ON r.workspace=m.workspace AND r.id='team';
ALTER TABLE context_roles RENAME TO context_roles_v5;
CREATE TABLE context_audience(
    id TEXT PRIMARY KEY REFERENCES contexts(id) ON DELETE CASCADE,
    role TEXT NOT NULL, rooms TEXT NOT NULL
);
INSERT INTO context_audience(id,role,rooms)
SELECT c.id,coalesce(r.role,''),'' FROM contexts c LEFT JOIN context_roles_v5 r ON r.id=c.id;
DROP TABLE context_roles_v5;
"""


def audience_trigger(name, change, table, row, condition=""):
    # These arguments are schema constants. The newest committed sequence also
    # distinguishes removal followed by re-enrollment in the same set of rooms.
    return f"""
CREATE TRIGGER {name} AFTER {change} ON {table} {condition} BEGIN
    INSERT INTO workspace_events(workspace,kind,scope,owner)
    VALUES({row}.workspace,'audience_changed','private',{row}.principal);
    INSERT INTO audience_versions VALUES({row}.workspace,{row}.principal,last_insert_rowid())
    ON CONFLICT(workspace,principal) DO UPDATE SET sequence=excluded.sequence;
END;
"""


MIGRATION += (
    audience_trigger("journal_role_changed", "UPDATE OF role", "members", "new", "WHEN new.role<>old.role")
    + audience_trigger("journal_room_grant", "INSERT", "room_members", "new")
    + audience_trigger("journal_room_revoke", "DELETE", "room_members", "old")
    + audience_trigger("journal_room_role_changed", "UPDATE OF role", "room_members", "new", "WHEN new.role<>old.role")
)


def room_id(value):
    from .store import Problem

    if not isinstance(value, str) or not ROOM_ID.fullmatch(value):
        raise Problem(422, "invalid_room_id")
    return value


def audience(db, actor):
    identity = (actor["workspace"], actor["principal"])
    sequence = db.execute("SELECT sequence FROM audience_versions WHERE workspace=? AND principal=?",
                          identity).fetchone()
    memberships = db.execute("SELECT room_id,role FROM room_members WHERE workspace=? AND principal=? ORDER BY room_id",
                             identity)
    return [sequence[0] if sequence else 0, [tuple(row) for row in memberships]]


def list_rooms(db, actor):
    return {"items": [dict(row) for row in db.execute(
        "SELECT r.id AS room_id,r.name,r.kind,m.role FROM rooms r JOIN room_members m ON "
        "m.workspace=r.workspace AND m.room_id=r.id WHERE r.workspace=? AND m.principal=? ORDER BY r.id",
        (actor["workspace"], actor["principal"]),
    )]}


def require_member(db, actor, ref):
    from .store import Problem

    role = db.execute("SELECT role FROM room_members WHERE workspace=? AND room_id=? AND principal=?",
                      (actor["workspace"], ref, actor["principal"])).fetchone()
    if role is None:
        raise Problem(404, "not_found")
    return role[0]


def insert(db, workspace, ref, name, kind, creator, position=None):
    sequence = db.execute("INSERT INTO workspace_events(workspace,kind,scope,owner) VALUES (?,?,?,?)",
                          (workspace, "room_created", f"room:{ref}", creator)).lastrowid
    db.execute("INSERT INTO rooms VALUES (?,?,?,?,?,?)", (workspace, ref, name, kind, creator, sequence))
    db.execute("INSERT INTO room_members VALUES (?,?,?,'maintainer')", (workspace, ref, creator))
    positioning.initialize(db, workspace, ref, "", creator, position)
    positioning.initialize(db, workspace, ref, creator, creator)


def enroll_team(db, workspace, principal):
    if db.execute("SELECT 1 FROM rooms WHERE workspace=? AND id='team'", (workspace,)).fetchone() is None:
        insert(db, workspace, "team", "team", "team", principal)
    else:
        db.execute("INSERT INTO room_members VALUES (?,'team',?,'member')", (workspace, principal))
        positioning.initialize(db, workspace, "team", principal, principal)


def create(db, actor, body):
    from .store import Problem, text

    if actor["role"] != "admin":
        raise Problem(403, "room_admin_required")
    ref = room_id(body.get("room_id"))
    name = text(body.get("name", ref), 128)
    kind = body.get("kind", "project")
    if ref == "team" or kind not in ("project", "external"):
        raise Problem(422, "invalid_room")
    workspace = actor["workspace"]
    if db.execute("SELECT 1 FROM rooms WHERE workspace=? AND (id=? OR name=?)", (workspace, ref, name)).fetchone():
        raise Problem(409, "room_conflict")
    insert(db, workspace, ref, name, kind, actor["principal"], body.get("position"))
    return {"room_id": ref, "name": name, "kind": kind, "role": "maintainer"}


def set_member(db, actor, ref, principal, role):
    from .store import Problem, text

    ref = room_id(ref)
    if require_member(db, actor, ref) != "maintainer":
        raise Problem(403, "room_maintenance_denied")
    principal = text(principal, 64)
    if role not in ("maintainer", "member", "remove"):
        raise Problem(422, "invalid_room_role")
    workspace = actor["workspace"]
    if not db.execute("SELECT 1 FROM members WHERE workspace=? AND principal=?", (workspace, principal)).fetchone():
        raise Problem(404, "not_found")
    if role != "maintainer" and db.execute(
        "SELECT 1 FROM room_members WHERE workspace=? AND room_id=? GROUP BY workspace,room_id "
        "HAVING count(CASE WHEN role='maintainer' THEN 1 END)=1 AND "
        "count(CASE WHEN role='maintainer' AND principal=? THEN 1 END)=1",
        (workspace, ref, principal),
    ).fetchone():
        raise Problem(409, "last_room_maintainer")
    if role == "remove":
        db.execute("DELETE FROM room_members WHERE workspace=? AND room_id=? AND principal=?",
                   (workspace, ref, principal))
    else:
        existing = db.execute("SELECT 1 FROM room_members WHERE workspace=? AND room_id=? AND principal=?",
                              (workspace, ref, principal)).fetchone()
        db.execute("INSERT INTO room_members VALUES (?,?,?,?) ON CONFLICT(workspace,room_id,principal) "
                   "DO UPDATE SET role=excluded.role WHERE role<>excluded.role", (workspace, ref, principal, role))
        if existing is None:
            positioning.initialize(db, workspace, ref, principal, actor["principal"], reset=True)
    return {"room_id": ref, "principal": principal, "role": role}
