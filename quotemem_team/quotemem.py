"""Read an exact QuoteMem provenance revision for a managed import."""

import json
import os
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
"""


class QuoteUnavailable(Problem):
    def __init__(self):
        super().__init__(404, "quotemem_quote_unavailable")


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def read_quote(url, user_id, memory_id, revision_id, quote_index):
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
    payload = {
        "schema_version": 2,
        "user_id": user_id,
        "target": {"kind": "memory", "memory_id": memory_id, "revision_id": revision_id},
    }
    request = Request(
        url.rstrip("/") + "/memory/provenance",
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
        raise Problem(502, "quotemem_rejected_request") from None
    except (URLError, OSError, ValueError):
        raise Problem(502, "quotemem_unavailable") from None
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
        if item["byte_end"] - item["byte_start"] != len(item["quote"].encode()):
            raise ValueError
        return {
            "quote": text(item["quote"], 4000),
            "source": f"quotemem:{memory_id}:{revision_id}:{item['evidence_id']}:"
                      f"{item['byte_start']}-{item['byte_end']}",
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
                result = db.execute(
                    "UPDATE evidence SET withdrawn=1 WHERE id=? AND withdrawn=0",
                    (binding["evidence_id"],),
                )
                counts["withdrawn"] += result.rowcount
    return counts
