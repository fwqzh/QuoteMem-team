"""Trusted verification receipts bound to exact contribution inputs."""

import hashlib
import os
import re
import stat
from pathlib import Path
from uuid import uuid4

from .store import Problem, digest, text

SCHEMA = """
CREATE TABLE IF NOT EXISTS verification_rules(
    workspace TEXT PRIMARY KEY, version TEXT NOT NULL, label TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS verification_receipts(
    id TEXT PRIMARY KEY, workspace TEXT NOT NULL, task_id TEXT NOT NULL,
    rule TEXT NOT NULL, verifier TEXT NOT NULL, fingerprint TEXT NOT NULL
);
"""


MAX_ARTIFACTS = 20


def check_local_artifacts(directory, contribution, max_bytes, inputs):
    """Read content-addressed objects from an operator-selected, immutable store."""
    if not isinstance(contribution, dict):
        raise Problem(422, "invalid_verification_input")
    artifacts = contribution.get("artifacts")
    if not isinstance(artifacts, list) or not 1 <= len(artifacts) <= MAX_ARTIFACTS:
        raise Problem(422, "invalid_verification_input")
    keys = set()
    for artifact in [*artifacts, *inputs]:
        if not isinstance(artifact, dict):
            raise Problem(422, "invalid_verification_input")
        expected = artifact.get("sha256")
        if (not isinstance(expected, str) or not re.fullmatch("[0-9a-f]{64}", expected)
                or artifact.get("locator") != f"urn:sha256:{expected}"):
            raise Problem(422, "invalid_local_artifact_locator")
        keys.add(expected)
    for expected in sorted(keys):
        path = Path(directory) / expected
        try:
            # The digest is a flat name. Reject symlinks and avoid blocking on
            # special files even if the store directory has been misconfigured.
            flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
            with open(path, "rb", opener=lambda name, _: os.open(name, flags)) as source:
                info = os.fstat(source.fileno())
                if not stat.S_ISREG(info.st_mode):
                    raise Problem(409, "artifact_unavailable")
                if info.st_size > max_bytes:
                    raise Problem(422, "artifact_verification_budget_exceeded")
                checksum = hashlib.sha256()
                while chunk := source.read(min(1024 * 1024, max_bytes + 1)):
                    max_bytes -= len(chunk)
                    if max_bytes < 0:
                        raise Problem(422, "artifact_verification_budget_exceeded")
                    checksum.update(chunk)
        except OSError:
            raise Problem(409, "artifact_unavailable") from None
        if checksum.hexdigest() != expected:
            raise Problem(409, "artifact_digest_mismatch")


def require_admin(actor):
    if actor["role"] != "admin":
        raise Problem(403, "verification_denied")


def rule(db, actor):
    return db.execute("SELECT version,label FROM verification_rules WHERE workspace=?",
                      (actor["workspace"],)).fetchone()


def set_rule(db, actor, body):
    require_admin(actor)
    label = text(body.get("label"), 120)
    previous = rule(db, actor)
    expected = body.get("expected_version")
    if expected != (previous["version"] if previous else None):
        raise Problem(409, "verification_rule_conflict")
    version = uuid4().hex
    db.execute(
        "INSERT INTO verification_rules VALUES (?,?,?) "
        "ON CONFLICT(workspace) DO UPDATE SET version=excluded.version,label=excluded.label",
        (actor["workspace"], version, label),
    )
    return {"version": version, "label": label}


def fingerprint(body):
    return digest({key: value for key, value in body.items() if key != "verification_receipt"})


def attest(db, actor, task_id, body):
    require_admin(actor)
    version = text(body.get("rule_version"), 64)
    current = rule(db, actor)
    contribution = body.get("contribution")
    if not isinstance(contribution, dict) or not contribution.get("artifacts"):
        raise Problem(422, "invalid_verification_input")
    if current is None or version != current["version"]:
        raise Problem(409, "verification_rule_conflict")
    ref = uuid4().hex
    db.execute("INSERT INTO verification_receipts VALUES (?,?,?,?,?,?)",
               (ref, actor["workspace"], task_id, version, actor["principal"], fingerprint(contribution)))
    return {"verification_receipt": ref, "rule_version": version}


def verify(db, actor, task_id, body):
    current = rule(db, actor)
    if current is None or not body.get("artifacts"):
        return
    ref = body.get("verification_receipt")
    if not isinstance(ref, str):
        raise Problem(409, "verification_required")
    receipt = db.execute(
        "SELECT fingerprint FROM verification_receipts WHERE id=? AND workspace=? AND task_id=? "
        "AND rule=?",
        (ref, actor["workspace"], task_id, current["version"]),
    ).fetchone()
    if receipt is None or receipt["fingerprint"] != fingerprint(body):
        raise Problem(409, "artifact_revalidation_required")
