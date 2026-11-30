"""Append-only withdrawal statements held by the existing Team authority."""

import json
import os
import time
from hashlib import sha256
from pathlib import Path
from uuid import uuid4

from cryptography.exceptions import InvalidSignature, UnsupportedAlgorithm
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

from . import journal
from .store import Problem, digest, encode, text
from .visibility import room_audience, scoped, visible_sql

MIGRATION = """
CREATE TABLE withdrawal_receipts(
    id TEXT PRIMARY KEY, workspace TEXT NOT NULL, scope TEXT NOT NULL, owner TEXT NOT NULL,
    requested_by TEXT NOT NULL, target_kind TEXT NOT NULL, target_id TEXT NOT NULL,
    operation_id TEXT NOT NULL, reason_code TEXT NOT NULL,
    UNIQUE(workspace,target_kind,target_id)
);
CREATE TABLE withdrawal_segments(
    receipt_id TEXT NOT NULL REFERENCES withdrawal_receipts(id), seq INTEGER NOT NULL,
    payload TEXT NOT NULL, digest TEXT NOT NULL,
    PRIMARY KEY(receipt_id,seq)
);
CREATE TRIGGER withdrawal_segments_keep BEFORE UPDATE ON withdrawal_segments BEGIN
    SELECT raise(ABORT,'withdrawal segments are append-only');
END;
CREATE TRIGGER withdrawal_segments_retain BEFORE DELETE ON withdrawal_segments BEGIN
    SELECT raise(ABORT,'withdrawal segments are append-only');
END;
CREATE TABLE withdrawal_receipt_jobs(
    receipt_id TEXT PRIMARY KEY REFERENCES withdrawal_receipts(id),
    job_id TEXT NOT NULL REFERENCES quote_withdrawals(id)
);
CREATE INDEX withdrawal_receipts_by_job ON withdrawal_receipt_jobs(job_id);
"""

FORMAT = "quotemem-team.withdrawal.v1"
REASONS = {"requested", "incorrect", "obsolete", "privacy", "duplicate", "upstream_requested"}
FINAL = {"upstream_confirmed", "upstream_unavailable", "upstream_skipped"}
WORKER_STEPS = FINAL | {"upstream_failed", "upstream_needs_review"}
NEXT = {
    "local_retracted": {"upstream_pending", "upstream_skipped", "upstream_unavailable"},
    "upstream_pending": WORKER_STEPS,
    "upstream_failed": WORKER_STEPS,
    "upstream_needs_review": {"upstream_pending", "upstream_skipped"},
}
LIMITS = {"backups": "unverified", "exports": "unverified", "previously_provided_copies": "unverified"}
ATTESTATION = {
    "team": "Team stopped serving the target and its affected revisions after the recorded sequence. "
            "Delivery counts describe contexts already served by Team.",
    "limits": "Backup deletion, export recall, and removal from previously delivered model contexts are unverified.",
}


def inaccessible(db, workspace):
    from .store import INACCESSIBLE_REVISIONS

    return {row[0] for row in db.execute(INACCESSIBLE_REVISIONS + "SELECT id FROM invalid", {"workspace": workspace})}


def requested(reason, operation):
    if not isinstance(reason, str) or reason not in REASONS:
        raise Problem(422, "invalid_withdrawal_reason")
    return text(operation, 128) if operation is not None else uuid4().hex


def _row(db, receipt_id, actor=None):
    if actor is None:
        result = db.execute("SELECT * FROM withdrawal_receipts WHERE id=?", (receipt_id,)).fetchone()
    else:
        result = db.execute(
            "SELECT r.* FROM withdrawal_receipts r WHERE r.id=:id AND r.workspace=:workspace AND "
            "(r.requested_by=:owner OR r.owner=:owner OR (:is_admin AND r.scope<>'private')) AND " + visible_sql("r"),
            {**scoped(actor), "id": receipt_id},
        ).fetchone()
    if result is None:
        raise Problem(404, "not_found")
    return result


def _last(db, receipt_id):
    row = db.execute("SELECT payload,digest FROM withdrawal_segments WHERE receipt_id=? ORDER BY seq DESC LIMIT 1",
                     (receipt_id,)).fetchone()
    return {**json.loads(row["payload"]), "digest": row["digest"]} if row else None


def append(db, receipt_id, stage, **details):
    last = _last(db, receipt_id)
    if last is None:
        if stage != "local_retracted":
            raise Problem(409, "receipt_transition_conflict")
    elif last["terminal"] or stage not in NEXT.get(last["stage"], set()):
        raise Problem(409, "receipt_transition_conflict")
    seq = last["created_seq"] + 1 if last else 1
    payload = {"schema_version": 1, "receipt_id": receipt_id, "created_seq": seq, "stage": stage,
               "terminal": stage in FINAL or (last is None and not details["upstream_applicable"]),
               "created_at_ms": time.time_ns() // 1_000_000,
               "previous_digest": last["digest"] if last else None, **details}
    db.execute("INSERT INTO withdrawal_segments VALUES (?,?,?,?)", (receipt_id, seq, encode(payload), digest(payload)))
    return {"receipt_id": receipt_id, "stage": stage}


def replay(db, actor, kind, target, *, operation=None, reason="requested", local_operator=False):
    requested(reason, operation)
    row = db.execute("SELECT id,operation_id,reason_code FROM withdrawal_receipts "
                     "WHERE workspace=? AND target_kind=? AND target_id=?", (actor["workspace"], kind, target)).fetchone()
    if not row:
        return None
    _row(db, row["id"], None if local_operator else actor)
    if operation is not None and operation == row["operation_id"] and reason != row["reason_code"]:
        raise Problem(409, "idempotency_conflict")
    return {"receipt_id": row["id"], "stage": _last(db, row["id"])["stage"]}


def start(db, actor, kind, target, scope, owner, before, *, operation=None, reason="requested"):
    operation_id = requested(reason, operation)
    workspace = actor["workspace"]
    ref = uuid4().hex
    audience = room_audience(scope)
    room = audience[0] if audience else None
    policy = db.execute("SELECT version FROM position_heads WHERE workspace=? AND room_id=? AND subject=''",
                        (workspace, room)).fetchone()
    affected = inaccessible(db, workspace) - before
    affected.discard(target)
    delivered_ids = affected | ({target} if kind == "revision" else set())
    db.execute("DELETE FROM room_memory_vectors WHERE revision_id IN (SELECT value FROM json_each(?))",
               (encode(sorted(delivered_ids)),))
    deliveries = [dict(row) for row in db.execute(
        "SELECT revision_id,principal,context_id,generation FROM context_deliveries "
        "WHERE workspace=? AND revision_id IN (SELECT value FROM json_each(?)) "
        "ORDER BY revision_id,principal,context_id,generation", (workspace, encode(sorted(delivered_ids))),
    )]
    upstream = kind == "evidence" and db.execute(
        "SELECT 1 FROM quotemem_bindings WHERE evidence_id=?", (target,),
    ).fetchone() is not None
    db.execute("INSERT INTO withdrawal_receipts VALUES (?,?,?,?,?,?,?,?,?)",
               (ref, workspace, scope, owner, actor["principal"], kind, target, operation_id, reason))
    return append(db, ref, "local_retracted", workspace=workspace, room_id=room, target_kind=kind, target_id=target,
                  requested_by=actor["principal"], credential_kind=dict(actor).get("credential_kind", "agent"),
                  operation_id=operation_id, reason_code=reason, policy_version=policy[0] if policy else None,
                  derived_revision_ids=sorted(affected), derived_count=len(affected), delivered_to=deliveries,
                  served_after_seq=journal.watermark(db, workspace), upstream_applicable=upstream, **LIMITS)


def job_transition(db, job_id, stage, **details):
    for row in db.execute("SELECT receipt_id FROM withdrawal_receipt_jobs WHERE job_id=?", (job_id,)):
        append(db, row["receipt_id"], stage, upstream_operation_id=job_id, **details)


def skip_upstream(db, receipt_id):
    _row(db, receipt_id)
    job = db.execute("SELECT job_id FROM withdrawal_receipt_jobs WHERE receipt_id=?", (receipt_id,)).fetchone()
    if job is None:
        return append(db, receipt_id, "upstream_skipped", reason_code="operator_skipped")
    ended = db.execute("UPDATE quote_withdrawals SET state='done',owner=NULL,lease_until=NULL "
                       "WHERE id=? AND state<>'done' AND (lease_until IS NULL OR lease_until<=?)",
                       (job[0], time.time())).rowcount
    if not ended:
        raise Problem(409, "upstream_job_active_or_complete")
    db.execute("DELETE FROM quote_withdrawal_schedule WHERE job_id=?", (job[0],))
    job_transition(db, job[0], "upstream_skipped", reason_code="operator_skipped")
    return {"receipt_id": receipt_id, "stage": "upstream_skipped"}


def retry_upstream(db, receipt_id, expected_revision=None):
    _row(db, receipt_id)
    job = db.execute(
        "SELECT j.id,j.revision_id FROM quote_withdrawals j JOIN withdrawal_receipt_jobs r ON r.job_id=j.id "
        "WHERE r.receipt_id=? AND j.state='needs_review'", (receipt_id,),
    ).fetchone()
    if job is None:
        raise Problem(409, "upstream_job_not_under_review")
    changed = _last(db, receipt_id)["reason_code"] == "quotemem_revision_changed"
    if changed and expected_revision is None:
        raise Problem(422, "expected_revision_required")
    if not changed and expected_revision is not None:
        raise Problem(422, "unexpected_replacement_revision")
    revision = text(expected_revision, 128) if expected_revision is not None else job["revision_id"]
    db.execute("UPDATE quote_withdrawals SET state='pending',revision_id=? WHERE id=?", (revision, job["id"]))
    db.execute("DELETE FROM quote_withdrawal_schedule WHERE job_id=?", (job["id"],))
    job_transition(db, job["id"], "upstream_pending", revision_id=revision)
    return {"receipt_id": receipt_id, "stage": "upstream_pending"}


def _public_segment(segment, previous_digest):
    fields = ("schema_version", "receipt_id", "created_seq", "stage", "terminal", "created_at_ms")
    public = {name: segment[name] for name in fields}
    public["previous_digest"] = previous_digest
    if segment["stage"] == "local_retracted":
        fields = ("target_kind", "target_id", "derived_count", "served_after_seq", "upstream_applicable")
        public.update({name: segment[name] for name in fields})
        public.update(LIMITS)
        public["delivery_count"] = len(segment["delivered_to"])
        public["recipient_count"] = len({entry["principal"] for entry in segment["delivered_to"]})
    if segment["stage"] == "upstream_skipped":
        public["reason_code"] = "operator_skipped"
    if segment["stage"] == "upstream_needs_review" or "retry_at_ms" in segment:
        public["reason_code"] = segment["reason_code"]
    if "retry_at_ms" in segment:
        public["retry_at_ms"] = segment["retry_at_ms"]
    return {**public, "digest": digest(public)}


def read(db, receipt_id, *, actor=None, internal=False):
    _row(db, receipt_id, actor)
    segments = []
    internal_previous = None
    for row in db.execute("SELECT payload,digest FROM withdrawal_segments WHERE receipt_id=? ORDER BY seq", (receipt_id,)):
        payload = json.loads(row["payload"])
        if (payload["previous_digest"] != internal_previous or digest(payload) != row["digest"]
                or payload["receipt_id"] != receipt_id or payload["created_seq"] != len(segments) + 1):
            raise Problem(409, "receipt_chain_invalid")
        internal_previous = row["digest"]
        segments.append({**payload, "digest": internal_previous} if internal else
                        _public_segment(payload, segments[-1]["digest"] if segments else None))
    if not segments:
        raise Problem(409, "receipt_chain_invalid")
    head = segments[-1]
    return {"format": FORMAT, "receipt_id": receipt_id, "segments": segments, "digest": head["digest"],
            "stage": head["stage"], "terminal": head["terminal"], "attestation": ATTESTATION.copy()}


def _key_id(key):
    return sha256(key.public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)).hexdigest()


def signing_key():
    path = os.environ.get("TEAM_RECEIPT_SIGNING_KEY")
    if not path:
        return None
    try:
        key = serialization.load_pem_private_key(Path(path).read_bytes(), None)
        if not isinstance(key, Ed25519PrivateKey):
            raise ValueError
    except (OSError, TypeError, ValueError, UnsupportedAlgorithm):
        raise Problem(503, "receipt_signing_key_invalid") from None
    return key


def sign(receipt):
    key = signing_key()
    if key is None:
        return receipt
    payload = {**receipt, "key_id": _key_id(key.public_key())}
    return {**payload, "signature": key.sign(encode(payload).encode()).hex()}


def keygen(private_path, public_path):
    key = Ed25519PrivateKey.generate()
    with os.fdopen(os.open(private_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as destination:
        destination.write(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                            serialization.NoEncryption()))
    try:
        with public_path.open("xb") as destination:
            destination.write(key.public_key().public_bytes(serialization.Encoding.PEM,
                                                           serialization.PublicFormat.SubjectPublicKeyInfo))
    except BaseException:
        private_path.unlink()
        raise


def verify(receipt, public_key):
    failure = {"verified": False, "reason": "invalid_signature_or_chain"}
    try:
        key = serialization.load_pem_public_key(public_key)
        if not isinstance(key, Ed25519PublicKey) or receipt["key_id"] != _key_id(key):
            return failure
        key.verify(bytes.fromhex(receipt["signature"]), encode({k: v for k, v in receipt.items() if k != "signature"}).encode())
        previous = None
        if receipt["format"] != FORMAT or not receipt["segments"]:
            return failure
        for seq, segment in enumerate(receipt["segments"], 1):
            stage = segment["stage"]
            terminal = stage in FINAL or (seq == 1 and not segment["upstream_applicable"])
            if (segment["schema_version"] != 1 or segment["receipt_id"] != receipt["receipt_id"]
                    or segment["created_seq"] != seq or segment["terminal"] is not terminal
                    or segment["previous_digest"] != (previous["digest"] if previous else None)
                    or segment["digest"] != digest({k: v for k, v in segment.items() if k != "digest"})
                    or (previous is None and stage != "local_retracted")
                    or (previous and (previous["terminal"] or stage not in NEXT[previous["stage"]]))):
                return failure
            previous = segment
        if any(receipt[name] != previous[name] for name in ("digest", "stage", "terminal")):
            return failure
        return {"verified": previous["terminal"], "integrity_verified": True,
                "reason": "terminal" if previous["terminal"] else "pending",
                "stage": previous["stage"], "terminal": previous["terminal"]}
    except (InvalidSignature, TypeError, ValueError, KeyError, AttributeError, RecursionError, UnsupportedAlgorithm):
        return failure


def verify_against_current(candidate, current):
    key = signing_key()
    if key is None:
        raise Problem(409, "receipt_signing_not_configured")
    if not isinstance(candidate, dict) or candidate.get("receipt_id") != current["receipt_id"]:
        return {"verified": False, "reason": "receipt_id_mismatch", "is_current": False}
    public_key = key.public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
    result = verify(candidate, public_key)
    return {**result, "is_current": result.get("integrity_verified", False) and candidate["digest"] == current["digest"]}
