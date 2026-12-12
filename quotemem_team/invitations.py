"""Local issuance, public preview and atomic enrollment of a new member."""
import hashlib
import hmac
import re
import secrets
import time

from . import rooms
from .store import Problem

NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}")
KEY = re.compile(r"[A-Za-z0-9_-]{43}")
ID = re.compile(r"[0-9a-f]{32}")


def fingerprint(value):
    return hashlib.sha256(value.encode()).hexdigest()


def issue(db, actor, room, *, uses=1, hours=24):
    if rooms.require_member(db, actor, room) != "maintainer":
        raise Problem(403, "room_maintenance_denied")
    if not (0 <= uses <= 10000 and 0 <= hours <= 8760):
        raise Problem(422, "invalid_invite_limits")
    ref, secret = secrets.token_hex(16), secrets.token_urlsafe(32)
    until = int(time.time()) + hours * 3600 if hours else None
    db.execute("INSERT INTO team_invites VALUES (?,?,?,?,?,?,?,0)",
               (ref, actor["workspace"], room, fingerprint(secret), actor["principal"], until, uses or None))
    return {"id": ref, "secret": secret, "expires_at": until, "capacity": uses or None}


def lookup(db, workspace, ref):
    invite = db.execute(
        "SELECT i.*, (SELECT count(*) FROM team_enrollments WHERE invite_id=i.id) AS used "
        "FROM team_invites i JOIN members m ON m.workspace=i.workspace AND m.principal=i.issuer "
        "JOIN room_members r ON r.workspace=i.workspace AND r.principal=i.issuer AND r.room_id=i.room_id "
        "WHERE i.workspace=? AND i.id=? AND m.token_hash IS NOT NULL AND r.role='maintainer'",
        (workspace, ref),
    ).fetchone()
    if not invite:
        raise Problem(404, "invalid_invite")
    return invite


def preview(db, path):
    parts = path.split("/")
    if len(parts) != 4 or not NAME.fullmatch(parts[2]) or not ID.fullmatch(parts[3]):
        raise Problem(404, "invalid_invite")
    invite = lookup(db, parts[2], parts[3])
    # A preview (including a chat app's URL unfurl) never spends the invitation.
    return {"protocol": "quotemem-team/1", "workspace": parts[2], "room_id": invite["room_id"],
            "id": parts[3], "expires_at": invite["expires_at"],
            "available": available(invite),
            "instructions": "在 DSH 中粘贴含 # 后半段的完整邀请链接，按 fwqzh/QuoteMem-team 的 docs/onboarding.md 加入。"}


def available(invite):
    return bool(not invite["revoked"]
                and (invite["expires_at"] is None or time.time() < invite["expires_at"])
                and (invite["capacity"] is None or invite["used"] < invite["capacity"]))


def accept(db, workspace, body):
    """Caller holds BEGIN IMMEDIATE. Never adopt or rotate an existing principal."""
    patterns = {"id": ID, "secret": KEY, "principal": NAME, "device_key": KEY}
    if (body.keys() != patterns.keys() or not NAME.fullmatch(workspace)
            or any(not isinstance(body[k], str) or not p.fullmatch(body[k]) for k, p in patterns.items())):
        raise Problem(422, "invalid_enrollment")
    ref, principal = body["id"], body["principal"]
    invite = lookup(db, workspace, ref)
    if not hmac.compare_digest(invite["secret_hash"], fingerprint(body["secret"])):
        raise Problem(404, "invalid_invite")
    if body["secret"] == body["device_key"]:
        raise Problem(422, "invalid_device_key")
    device = fingerprint(body["device_key"])
    room = invite["room_id"]
    result = {"workspace": workspace, "room_id": room, "principal": principal}
    # Retry after a lost reply. Never re-grant a revoked credential or a removed Room.
    if db.execute("SELECT 1 FROM team_enrollments WHERE invite_id=? AND principal=? AND device_hash=?",
                  (ref, principal, device)).fetchone():
        return result
    if not available(invite):
        raise Problem(410, "invite_closed")
    if db.execute("SELECT 1 FROM members WHERE workspace=? AND principal=?", (workspace, principal)).fetchone():
        raise Problem(409, "choose_another_name")
    if db.execute("SELECT 1 FROM actor_credentials WHERE token_hash=? UNION ALL "
                  "SELECT 1 FROM team_enrollments WHERE device_hash=? UNION ALL "
                  "SELECT 1 FROM members WHERE token_hash=?", (device, device, device)).fetchone():
        raise Problem(409, "device_already_enrolled")
    # Member enablement uses a random, discarded legacy token. Only the named agent key is installed.
    db.execute("INSERT INTO members VALUES (?,?,?,'member')", (workspace, principal, secrets.token_hex(32)))
    db.execute("INSERT INTO actor_credentials VALUES (?,?,'dsh','agent',?)", (workspace, principal, device))
    rooms.set_member(db, {"workspace": workspace, "principal": invite["issuer"]}, room, principal, "member")
    db.execute("INSERT INTO team_enrollments VALUES (?,?,?,?)", (ref, principal, device, int(time.time())))
    return result
