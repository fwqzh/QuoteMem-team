"""Membership and administration for shared-memory rooms."""

from uuid import uuid4

from .store import Problem, text


SCHEMA = """
CREATE TABLE IF NOT EXISTS rooms(
    id TEXT PRIMARY KEY, workspace TEXT NOT NULL, name TEXT NOT NULL,
    kind TEXT NOT NULL CHECK(kind IN ('team','project','external')),
    created_by TEXT NOT NULL,
    UNIQUE(workspace,name), UNIQUE(workspace,id)
);
CREATE TABLE IF NOT EXISTS room_members(
    workspace TEXT NOT NULL, room_id TEXT NOT NULL, principal TEXT NOT NULL,
    role TEXT NOT NULL CHECK(role IN ('maintainer','member')),
    PRIMARY KEY(room_id,principal),
    FOREIGN KEY(workspace,room_id) REFERENCES rooms(workspace,id),
    FOREIGN KEY(workspace,principal) REFERENCES members(workspace,principal)
);
CREATE INDEX IF NOT EXISTS room_members_principal ON room_members(workspace,principal,room_id);
INSERT INTO rooms(id,workspace,name,kind,created_by)
SELECT lower(hex(randomblob(16))), w.workspace, 'team', 'team', (
    SELECT m.principal FROM members m WHERE m.workspace=w.workspace
    ORDER BY (m.role='admin') DESC,m.principal LIMIT 1
)
FROM (SELECT DISTINCT workspace FROM members) w WHERE true
ON CONFLICT(workspace,name) DO NOTHING;
INSERT OR IGNORE INTO room_members(workspace,room_id,principal,role)
SELECT r.workspace,r.id,m.principal,
       CASE WHEN r.created_by=m.principal OR m.role='admin' THEN 'maintainer' ELSE 'member' END
FROM rooms r JOIN members m ON m.workspace=r.workspace WHERE r.name='team' AND r.kind='team';
"""


READABLE_ROOMS = """
SELECT r.id AS room_id,r.name,r.kind,m.role
FROM room_members m JOIN rooms r ON r.workspace=m.workspace AND r.id=m.room_id
WHERE m.workspace=? AND m.principal=?
"""


def require_room(db, actor, room_id, *, maintain=False):
    row = db.execute(READABLE_ROOMS + " AND r.id=?",
                     (actor["workspace"], actor["principal"], room_id)).fetchone()
    if row is None:
        raise Problem(404, "not_found")
    if maintain and row["role"] != "maintainer":
        raise Problem(403, "room_maintenance_denied")
    return row


def list_rooms(db, actor):
    rooms = db.execute(READABLE_ROOMS + " ORDER BY r.name,r.id",
                       (actor["workspace"], actor["principal"]))
    return {"items": [dict(row) for row in rooms]}


def bootstrap_team(db, workspace, principal):
    ref = uuid4().hex
    inserted = db.execute(
        "INSERT INTO rooms VALUES (?,?,'team','team',?) ON CONFLICT(workspace,name) DO NOTHING",
        (ref, workspace, principal),
    ).rowcount
    if inserted:
        db.execute("INSERT INTO room_members VALUES (?,?,?,'maintainer')", (workspace, ref, principal))


def create_room(db, actor, body):
    workspace, principal = actor["workspace"], actor["principal"]
    if db.execute(
        "SELECT 1 FROM room_members WHERE workspace=? AND principal=? AND role='maintainer'",
        (workspace, principal),
    ).fetchone() is None:
        raise Problem(403, "room_maintenance_denied")

    name = text(body.get("name"), 120)
    kind = body.get("kind", "project")
    if kind not in ("team", "project", "external"):
        raise Problem(422, "invalid_room_kind")
    ref = uuid4().hex
    inserted = db.execute(
        "INSERT INTO rooms VALUES (?,?,?,?,?) ON CONFLICT(workspace,name) DO NOTHING",
        (ref, workspace, name, kind, principal),
    ).rowcount
    if not inserted:
        raise Problem(409, "room_name_unavailable")
    db.execute("INSERT INTO room_members VALUES (?,?,?,'maintainer')", (workspace, ref, principal))
    return dict(require_room(db, actor, ref))


def set_room_member(db, actor, room_id, principal, role):
    require_room(db, actor, room_id, maintain=True)
    workspace = actor["workspace"]
    if db.execute("SELECT 1 FROM members WHERE workspace=? AND principal=?",
                  (workspace, principal)).fetchone() is None:
        raise Problem(404, "not_found")
    current = db.execute("SELECT role FROM room_members WHERE room_id=? AND principal=?",
                         (room_id, principal)).fetchone()
    if current and current["role"] == "maintainer" and role != "maintainer":
        other = db.execute(
            "SELECT 1 FROM room_members WHERE room_id=? AND role='maintainer' AND principal<>? LIMIT 1",
            (room_id, principal),
        ).fetchone()
        if other is None:
            raise Problem(409, "last_room_maintainer")

    if role == "remove":
        changed = db.execute("DELETE FROM room_members WHERE room_id=? AND principal=?",
                             (room_id, principal)).rowcount
    else:
        if role not in ("member", "maintainer"):
            raise Problem(422, "invalid_room_role")
        changed = db.execute(
            "INSERT INTO room_members VALUES (?,?,?,?) "
            "ON CONFLICT(room_id,principal) DO UPDATE SET role=excluded.role "
            "WHERE room_members.role<>excluded.role",
            (workspace, room_id, principal, role),
        ).rowcount
    if changed:
        db.execute(
            "INSERT INTO workspace_events(workspace,kind,scope,owner) VALUES (?,'room_membership','private',?)",
            (workspace, principal),
        )
    return {"room_id": room_id, "principal": principal, "role": None if role == "remove" else role}
