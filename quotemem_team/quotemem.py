"""Read an exact QuoteMem provenance revision for a managed import."""

import json
import os
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from .store import Problem, text


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def read_quote(url, user_id, memory_id, revision_id, quote_index):
    parsed = urlsplit(url)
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
        error.close()
        raise Problem(502, "quotemem_rejected_request") from None
    except (URLError, OSError, ValueError):
        raise Problem(502, "quotemem_unavailable") from None
    try:
        data = value["data"]
        if (
            value["schema_version"] != 2 or data["redacted"] is not False
            or data["memory_id"] != memory_id or data["revision_id"] != revision_id
            or not 0 <= quote_index < len(data["quotes"])
        ):
            raise ValueError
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
