"""HTTP client and context patch application for Python-based agents."""

import json
import re
import ssl
from urllib.parse import urlsplit
from urllib.request import HTTPSHandler, Request, build_opener

from .quotemem import NoRedirect
from .store import encode


class WorkspaceClient:
    def __init__(self, url, workspace, token, ca_file=None):
        parsed = urlsplit(url)
        if parsed.scheme != "https" and (
            parsed.scheme != "http" or parsed.hostname not in {"localhost", "127.0.0.1", "::1"}
        ):
            raise ValueError("Use HTTPS or a loopback HTTP service")
        if (not parsed.hostname or parsed.username is not None or parsed.query or parsed.fragment
                or not re.fullmatch(r"[\w.-]+", workspace, re.ASCII) or workspace in {".", ".."}):
            raise ValueError("Invalid endpoint or workspace")
        self.base = f"{url.rstrip('/')}/v1/workspaces/{workspace}"
        self.token = token
        if ca_file:
            if parsed.scheme != "https":
                raise ValueError("A CA file requires HTTPS")
            context = ssl.create_default_context()
            context.load_verify_locations(cafile=ca_file)
            self.opener = build_opener(NoRedirect(), HTTPSHandler(context=context))
        else:
            self.opener = build_opener(NoRedirect())

    def post(self, route, body, *, operation_id=None, timeout=10):
        headers = {"Authorization": f"Bearer {self.token}", "Content-Type": "application/json"}
        if operation_id is not None:
            if not isinstance(operation_id, str) or not re.fullmatch(r"[!-~]{1,128}", operation_id):
                raise ValueError("Invalid operation ID")
            headers["Idempotency-Key"] = operation_id
        request = Request(f"{self.base}/{route}", encode(body).encode(), headers, method="POST")
        with self.opener.open(request, timeout=timeout) as response:
            return json.load(response)


def apply_context_patch(view, delta):
    generation = view["generation"]
    if (delta["context_id"] != view["context_id"] or delta["base_generation"] != generation
            or delta["generation"] not in (generation, generation + 1)):
        raise ValueError("Mismatched context generation")
    items = {item["revision_id"]: item for item in view["items"]}
    if not set(delta["remove"]) <= items.keys():
        raise ValueError("Unknown revision in context removal")
    for revision in delta["remove"]:
        items.pop(revision, None)
    items.update((item["revision_id"], item) for item in delta["upsert"])
    order = delta["order"]
    if len(order) != len(items) or set(order) != items.keys():
        raise ValueError("Incomplete context patch")
    if delta["generation"] == generation and (
        delta["remove"] or delta["upsert"] or order != [item["revision_id"] for item in view["items"]]
    ):
        raise ValueError("Unexpected change within the same context generation")
    return {**view, "generation": delta["generation"], "items": [items[ref] for ref in order]}
