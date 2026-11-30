"""Read an exact QuoteMem provenance revision for a managed import."""

import json
import os
import time
from uuid import uuid4
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from .store import Problem, text


SCHEMA = """
CREATE TABLE IF NOT EXISTS quotemem_bindings(
    evidence_id TEXT PRIMARY KEY REFERENCES evidence(id),
    endpoint TEXT NOT NULL, user_id TEXT NOT NULL, memory_id TEXT NOT NULL,
    revision_id TEXT NOT NULL, quote_index INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS quote_withdrawals(
    id TEXT PRIMARY KEY, endpoint TEXT NOT NULL, user_id TEXT NOT NULL,
    memory_id TEXT NOT NULL, revision_id TEXT NOT NULL,
    state TEXT NOT NULL DEFAULT 'pending', owner TEXT, lease_until REAL,
    UNIQUE(endpoint,user_id,memory_id)
);
"""


class QuoteUnavailable(Problem):
    def __init__(self):
        super().__init__(404, "quotemem_quote_unavailable")


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def upstream_post(url, path, payload):
    parsed = urlsplit(url)
    if parsed.query or parsed.fragment or parsed.username is not None or not parsed.hostname:
        raise Problem(422, "invalid_quotemem_url")
    if parsed.scheme != "https" and (
        parsed.scheme != "http" or parsed.hostname not in {"localhost", "127.0.0.1", "::1"}
    ):
        raise Problem(422, "invalid_quotemem_url")
    token = os.environ.get("QUOTEMEM_TOKEN")
    if not token:
        raise Problem(422, "missing_quotemem_token")
    request = Request(
        url.rstrip("/") + path,
        data=json.dumps(payload).encode(),
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
        method="POST",
    )
    try:
        with build_opener(NoRedirect()).open(request, timeout=10) as response:
            raw = response.read(262145)
            if len(raw) > 262144:
                raise ValueError
            value = json.loads(raw)
    except HTTPError as error:
        with error:
            try:
                details = json.loads(error.read(8192))
            except (ValueError, OSError):
                details = {}
        if error.code == 404 and isinstance(details, dict) and (
            details.get("error") == "memory_not_found" or details.get("code") == "memory_not_found"
        ):
            raise QuoteUnavailable() from None
        if error.code in (401, 403):
            raise Problem(502, "quotemem_authorization_failed") from None
        if error.code in (408, 425, 429) or 500 <= error.code < 600:
            raise Problem(502, "quotemem_unavailable") from None
        raise Problem(502, "quotemem_rejected_request") from None
    except (URLError, OSError, ValueError):
        raise Problem(502, "quotemem_unavailable") from None
    return value


def read_quote(url, user_id, memory_id, revision_id, quote_index):
    value = upstream_post(url, "/memory/provenance", {
        "schema_version": 2, "user_id": user_id,
        "target": {"kind": "memory", "memory_id": memory_id, "revision_id": revision_id},
    })
    try:
        data = value["data"]
        if (
            value["schema_version"] != 2
            or data["memory_id"] != memory_id or data["revision_id"] != revision_id
            or type(data["redacted"]) is not bool or not isinstance(data["quotes"], list)
        ):
            raise ValueError
        if data["redacted"] or not 0 <= quote_index < len(data["quotes"]):
            raise QuoteUnavailable()
        item = data["quotes"][quote_index]
        start, end = item["byte_start"], item["byte_end"]
        proof = item["evidence_id"]
        quote = item["quote"]
        if (type(start) is not int or type(end) is not int or start < 0
                or not isinstance(proof, str) or not proof
                or not isinstance(quote, str) or end - start != len(quote.encode())):
            raise ValueError
        return {
            "quote": text(quote, 4000),
            "source": f"quotemem:{memory_id}:{revision_id}:{proof}:{start}-{end}",
        }
    except (KeyError, TypeError, ValueError, UnicodeError):
        raise Problem(502, "quotemem_provenance_unavailable") from None


def reconcile(store, endpoint, workspace):
    """Retire copied quotes after an authoritative withdrawal or content change."""
    endpoint = endpoint.rstrip("/")
    with store.transaction() as db:
        bindings = db.execute(
            "SELECT b.*,e.quote,e.source FROM quotemem_bindings b JOIN evidence e ON e.id=b.evidence_id "
            "WHERE b.endpoint=? AND e.workspace=? AND e.withdrawn=0",
            (endpoint, workspace),
        ).fetchall()
    counts = {"checked": 0, "withdrawn": 0, "unavailable": 0}
    for binding in bindings:
        try:
            current = read_quote(endpoint, binding["user_id"], binding["memory_id"],
                                 binding["revision_id"], binding["quote_index"])
            retire = current != {"quote": binding["quote"], "source": binding["source"]}
        except QuoteUnavailable:
            retire = True
        except Problem:
            counts["unavailable"] += 1
            continue
        counts["checked"] += 1
        if retire:
            with store.transaction(write=True) as db:
                row = db.execute(
                    "SELECT workspace,scope,owner,withdrawn FROM evidence WHERE id=? AND withdrawn=0",
                    (binding["evidence_id"],),
                ).fetchone()
                if row:
                    from . import receipts

                    result = store.retract_evidence(db, _operator(row), binding["evidence_id"], row,
                                                    reason="upstream_requested", local_operator=True)
                    receipts.append(db, result["receipt_id"], "upstream_unavailable")
                    counts["withdrawn"] += 1
    return counts


def _operator(row):
    return {"workspace": row["workspace"], "principal": "local-operator", "credential_kind": "human"}


def enqueue_withdrawal(store, evidence_id):
    """Stage a whole-memory upstream forget after hiding all matching copies."""
    with store.transaction(write=True) as db:
        from . import receipts

        binding = db.execute("SELECT * FROM quotemem_bindings WHERE evidence_id=?",
                             (evidence_id,)).fetchone()
        if binding is None:
            raise Problem(404, "quotemem_binding_not_found")
        target = (binding["endpoint"], binding["user_id"], binding["memory_id"])
        db.execute(
            "INSERT OR IGNORE INTO quote_withdrawals(id,endpoint,user_id,memory_id,revision_id) "
            "VALUES (?,?,?,?,?)", (uuid4().hex, *target, binding["revision_id"]),
        )
        job = dict(db.execute(
            "SELECT id AS operation_id,state,revision_id FROM quote_withdrawals "
            "WHERE endpoint=? AND user_id=? AND memory_id=?", target,
        ).fetchone())
        expected_revision = job.pop("revision_id")
        copies = db.execute("SELECT e.id,e.workspace,e.scope,e.owner,e.withdrawn FROM evidence e JOIN "
                            "quotemem_bindings b ON b.evidence_id=e.id WHERE b.endpoint=? AND b.user_id=? "
                            "AND b.memory_id=? ORDER BY e.id", target).fetchall()
        for row in copies:
            local = store.retract_evidence(db, _operator(row), row["id"], row, reason="upstream_requested",
                                           local_operator=True)
            ref = local.get("receipt_id")
            if ref and local["stage"] == "upstream_skipped" and job["state"] != "done":
                raise Problem(409, "upstream_previously_skipped")
            if ref and local["stage"] == "local_retracted" and job["state"] != "done":
                db.execute("INSERT INTO withdrawal_receipt_jobs VALUES (?,?)", (ref, job["operation_id"]))
                local = receipts.append(db, ref, "upstream_pending", upstream_operation_id=job["operation_id"],
                                        endpoint=binding["endpoint"], user_id=binding["user_id"],
                                        memory_id=binding["memory_id"], revision_id=expected_revision)
            if ref and row["id"] == evidence_id:
                job.update(receipt_id=ref, stage=local["stage"])
        return job


def forget_job(job):
    base = {"schema_version": 1, "user_id": job["user_id"],
            "client_session_id": "quotemem-team-withdrawal", "request_id": job["id"],
            "memory_id": job["memory_id"], "expected_revision_id": job["revision_id"]}
    # If the first execution lost its reply, confirm by checking visibility
    # before repeating the state-changing operation.
    try:
        reply = upstream_post(job["endpoint"], "/memory/provenance", {
            "schema_version": 2, "user_id": job["user_id"],
            "target": {"kind": "memory", "memory_id": job["memory_id"]},
        })
    except QuoteUnavailable:
        return "upstream_unavailable"
    data = reply.get("data") if isinstance(reply, dict) else None
    if not isinstance(data, dict) or data.get("revision_id") != job["revision_id"]:
        raise Problem(409, "quotemem_revision_changed")
    plan = upstream_post(job["endpoint"], "/memory/forget/prepare", base)
    if not isinstance(plan, dict) or not isinstance(plan.get("confirmation"), dict):
        raise Problem(502, "quotemem_forget_prepare_unavailable")
    result = upstream_post(job["endpoint"], "/memory/forget/confirm", plan["confirmation"])
    if not isinstance(result, dict) or result.get("status") != "verified":
        raise Problem(502, "quotemem_forget_not_verified")
    return "upstream_confirmed"


def run_withdrawals(store, endpoint):
    """Process persisted work with bounded leases and no network inside write transactions."""
    endpoint = endpoint.rstrip("/")
    counts = {"done": 0, "pending": 0}
    with store.transaction() as db:
        pending = [row[0] for row in db.execute(
            "SELECT j.id FROM quote_withdrawals j LEFT JOIN quote_withdrawal_schedule s ON s.job_id=j.id "
            "WHERE j.endpoint=? AND j.state IN ('pending','running') "
            "AND (j.lease_until IS NULL OR j.lease_until<=?) AND coalesce(s.retry_at,0)<=?",
            (endpoint, time.time(), time.time()),
        )]
    for ref in pending:
        owner = uuid4().hex
        now = time.time()
        with store.transaction(write=True) as db:
            claimed = db.execute(
                "UPDATE quote_withdrawals SET state='running',owner=?,lease_until=? "
                "WHERE id=? AND state IN ('pending','running') AND (lease_until IS NULL OR lease_until<=?) "
                "AND coalesce((SELECT retry_at FROM quote_withdrawal_schedule WHERE job_id=?),0)<=?",
                (owner, now + 90, ref, now, ref, now),
            ).rowcount
            if not claimed:
                continue
            job = db.execute("SELECT j.*,coalesce(s.attempts,0) AS attempts FROM quote_withdrawals j "
                             "LEFT JOIN quote_withdrawal_schedule s ON s.job_id=j.id WHERE j.id=?", (ref,)).fetchone()
        state = "done"
        details = {}
        try:
            stage = forget_job(job)
        except Problem as error:
            details["reason_code"] = error.code
            if error.code == "quotemem_unavailable":
                state = "pending"
                stage = "upstream_failed"
                delay = min(900, 15 * 2 ** min(job["attempts"], 6))
                details["retry_at_ms"] = int((time.time() + delay) * 1000)
            else:
                state = "needs_review"
                stage = "upstream_needs_review"
        with store.transaction(write=True) as db:
            applied = db.execute(
                "UPDATE quote_withdrawals SET state=?,owner=NULL,lease_until=NULL WHERE id=? AND owner=?",
                (state, ref, owner),
            ).rowcount
            if applied:
                from . import receipts

                if state == "pending":
                    db.execute("INSERT INTO quote_withdrawal_schedule VALUES (?,?,?) "
                               "ON CONFLICT(job_id) DO UPDATE SET attempts=excluded.attempts,retry_at=excluded.retry_at",
                               (ref, job["attempts"] + 1, details["retry_at_ms"] / 1000))
                else:
                    db.execute("DELETE FROM quote_withdrawal_schedule WHERE job_id=?", (ref,))
                receipts.job_transition(db, ref, stage, **details)
        counts["done" if state == "done" else "pending"] += applied
    with store.transaction() as db:
        counts["outstanding"] = db.execute(
            "SELECT count(*) FROM quote_withdrawals WHERE endpoint=? AND state<>'done'", (endpoint,)
        ).fetchone()[0]
    return counts
