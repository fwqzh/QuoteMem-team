"""Versioned room policy and a principal's private sharing policy."""

import json
import re
import time

MIGRATION = """
CREATE TABLE IF NOT EXISTS actor_credentials(
    workspace TEXT NOT NULL, principal TEXT NOT NULL, credential TEXT NOT NULL,
    kind TEXT NOT NULL CHECK(kind IN ('agent','human')), token_hash TEXT NOT NULL UNIQUE,
    PRIMARY KEY(workspace,principal,kind,credential),
    FOREIGN KEY(workspace,principal) REFERENCES members(workspace,principal)
);
CREATE TABLE IF NOT EXISTS position_versions(
    workspace TEXT NOT NULL, room_id TEXT NOT NULL, subject TEXT NOT NULL,
    version INTEGER NOT NULL, base_version INTEGER,
    state TEXT NOT NULL CHECK(state IN ('proposed','approved','declined')),
    profile TEXT NOT NULL, evidence_ids TEXT NOT NULL, reason TEXT NOT NULL,
    author TEXT NOT NULL, author_credential TEXT NOT NULL, created_at REAL NOT NULL,
    decided_by TEXT, decided_at REAL,
    PRIMARY KEY(workspace,room_id,subject,version),
    FOREIGN KEY(workspace,room_id) REFERENCES rooms(workspace,id)
);
CREATE TABLE IF NOT EXISTS position_heads(
    workspace TEXT NOT NULL, room_id TEXT NOT NULL, subject TEXT NOT NULL,
    version INTEGER NOT NULL,
    PRIMARY KEY(workspace,room_id,subject),
    FOREIGN KEY(workspace,room_id,subject,version)
        REFERENCES position_versions(workspace,room_id,subject,version)
);
INSERT OR IGNORE INTO position_versions
SELECT workspace,id,'',1,NULL,'approved',
       '{"purpose":"","collaboration":"","categories":[]}', '[]', 'Existing room',
       created_by,'system',0,created_by,0 FROM rooms;
INSERT OR IGNORE INTO position_versions
SELECT workspace,room_id,principal,1,NULL,'approved',
       '{"responsibilities":"","preferences":"","private_categories":[],"grants":{}}',
       '[]','Existing membership',principal,'system',0,principal,0 FROM room_members;
INSERT OR IGNORE INTO position_heads
SELECT workspace,room_id,subject,version FROM position_versions WHERE version=1;
"""

ROOM = {"purpose": "", "collaboration": "", "categories": []}
MEMBER = {"responsibilities": "", "preferences": "", "private_categories": [], "grants": {}}
CATEGORY = re.compile(r"[a-z][a-z0-9_-]{0,47}")
AUDIENCES = {"room", "maintainers"}


def _identity(actor, room, subject):
    return actor["workspace"], room, subject


def _current(db, identity):
    return db.execute("SELECT version FROM position_heads WHERE workspace=? AND room_id=? AND subject=?",
                      identity).fetchone()


def _serialize(row, head):
    data = dict(row)
    for field in ("profile", "evidence_ids"):
        data[field] = json.loads(data[field])
    if data["state"] == "approved":
        data["state"] = "current" if data["version"] == head else "past"
    return data


def _categories(value):
    from .store import Problem

    if (not isinstance(value, list) or len(value) > 32
            or any(not isinstance(name, str) or not CATEGORY.fullmatch(name) for name in value)
            or len(value) != len(set(value))):
        raise Problem(422, "invalid_position_categories")
    return sorted(value)


def _profile(value, member):
    from .store import Problem, text

    default = MEMBER if member else ROOM
    if not isinstance(value, dict) or not value.keys() <= default.keys():
        raise Problem(422, "invalid_position")
    result = {**default, **value}
    for field in (("responsibilities", "preferences") if member else ("purpose", "collaboration")):
        if result[field] != "":
            text(result[field], 2000)
    if member:
        result["private_categories"] = _categories(result["private_categories"])
        grants = result["grants"]
        if not isinstance(grants, dict):
            raise Problem(422, "invalid_position_grants")
        _categories(list(grants))
        if (any(not isinstance(audience, str) or audience not in AUDIENCES for audience in grants.values())
                or grants.keys() & set(result["private_categories"])):
            raise Problem(422, "invalid_position_grants")
    else:
        result["categories"] = _categories(result["categories"])
    return result


def _evidence_ids(db, actor, room, subject, value):
    from .store import Problem, Store, text

    if not isinstance(value, list) or len(value) > 16:
        raise Problem(422, "invalid_position_evidence")
    ids = list(dict.fromkeys(text(ref, 64) for ref in value))
    for ref in ids:
        evidence = Store.read_evidence(db, actor, ref)
        if not subject and evidence["scope"] not in ("team", f"room:{room}"):
            raise Problem(422, "restricted_position_evidence")
    return ids


def _version(db, identity, number):
    return db.execute(
        "SELECT * FROM position_versions WHERE workspace=? AND room_id=? AND subject=? AND version=?",
        (*identity, number),
    ).fetchone()


def _append(db, identity, base, profile, refs, reason, author, credential, *, approved):
    from .store import encode

    number = db.execute(
        "SELECT coalesce(max(version),0) + 1 FROM position_versions "
        "WHERE workspace=? AND room_id=? AND subject=?", identity,
    ).fetchone()[0]
    now = time.time()
    db.execute(
        "INSERT INTO position_versions VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (*identity, number, base, "approved" if approved else "proposed",
         encode(profile), encode(refs), reason, author, credential, now,
         author if approved else None, now if approved else None),
    )
    if approved:
        _set_head(db, identity, number)
    return number


def _set_head(db, identity, number):
    db.execute(
        "INSERT INTO position_heads VALUES (?,?,?,?) "
        "ON CONFLICT(workspace,room_id,subject) DO UPDATE SET version=excluded.version",
        (*identity, number),
    )


def initialize(db, workspace, room, subject, author, profile=None, *, reset=False):
    identity = workspace, room, subject
    existing = _current(db, identity)
    if existing is None or reset:
        _append(db, identity, existing[0] if existing else None, _profile(profile if profile is not None else {}, bool(subject)),
                [], "Room membership initialized" if subject else "Room created",
                author, "system", approved=True)


def _authorize(db, actor, room, member):
    from .rooms import require_member, room_id

    room = room_id(room)
    role = require_member(db, actor, room)
    return _identity(actor, room, actor["principal"] if member else ""), role


def view(db, actor, room, *, member=False):
    identity, role = _authorize(db, actor, room, member)
    head = _current(db, identity)[0]
    history = db.execute(
        "SELECT * FROM position_versions WHERE workspace=? AND room_id=? AND subject=? "
        "AND (state='approved' OR author=? OR ?) ORDER BY version DESC LIMIT 100",
        (*identity, actor["principal"], member or role == "maintainer"),
    )
    return {"room_id": room, "current": _serialize(_version(db, identity, head), head),
            "versions": [_serialize(row, head) for row in history]}


def current_profiles(db, actor, room):
    """Return the exact policy snapshots used to evaluate an agent proposal."""
    shared, _ = _authorize(db, actor, room, False)
    own = _identity(actor, room, actor["principal"])

    def load(identity):
        number = _current(db, identity)[0]
        return _serialize(_version(db, identity, number), number)

    return load(shared), load(own)


def edit(db, actor, room, body, *, member=False, direct=False):
    from .store import Problem, text

    identity, _ = _authorize(db, actor, room, member)
    if direct and (not member or actor["credential_kind"] != "human"):
        raise Problem(403, "human_confirmation_required")
    head = _current(db, identity)[0]
    if type(body.get("expected_version")) is not int or body["expected_version"] != head:
        raise Problem(409, "position_version_conflict")
    if "profile" not in body:
        raise Problem(422, "invalid_position")
    profile = _profile(body["profile"], member)
    reason = text(body.get("reason"), 1000)
    refs = _evidence_ids(db, actor, room, identity[-1], body.get("evidence_ids", []))
    version = _append(db, identity, head, profile, refs, reason, actor["principal"],
                      actor["credential"], approved=direct)
    return _serialize(_version(db, identity, version), version if direct else head)


def decide(db, actor, room, body, *, member=False):
    from .store import Problem

    identity, role = _authorize(db, actor, room, member)
    if actor["credential_kind"] != "human" or (not member and role != "maintainer"):
        raise Problem(403, "human_confirmation_required")
    version, approve = body.get("version"), body.get("approve")
    if type(version) is not int or version < 1 or type(approve) is not bool:
        raise Problem(422, "invalid_position_decision")
    row = _version(db, identity, version)
    if row is None:
        raise Problem(404, "not_found")
    head = _current(db, identity)[0]
    wanted = "approved" if approve else "declined"
    if row["state"] != "proposed":
        if row["state"] == wanted:
            return _serialize(row, head)
        raise Problem(409, "position_already_decided")
    if approve and row["base_version"] != head:
        raise Problem(409, "position_version_conflict")
    if approve:
        _evidence_ids(db, actor, room, identity[-1], json.loads(row["evidence_ids"]))
    db.execute("UPDATE position_versions SET state=?,decided_by=?,decided_at=? "
               "WHERE workspace=? AND room_id=? AND subject=? AND version=?",
               (wanted, actor["principal"], time.time(), *identity, version))
    if approve:
        _set_head(db, identity, version)
    return _serialize(_version(db, identity, version), version if approve else head)
