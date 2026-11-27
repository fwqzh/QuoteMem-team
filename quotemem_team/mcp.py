"""Stdio MCP adapter for one credential-bound workspace."""

import json
import os
import re
import ssl
import sys
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlsplit
from urllib.request import HTTPSHandler, Request, build_opener

from .quotemem import NoRedirect
from .store import encode

STRING = {"type": "string"}
INTEGER = {"type": "integer"}
ARRAY = {"type": "array"}
BOOLEAN = {"type": "boolean"}

TOOLS = {
    "workspace_identity": ("Identify the authenticated workspace, principal and role.", "identity", {}, []),
    "context_build": ("Build an authorized context.", "contexts",
                      {"query": STRING, "task_id": STRING, "budget_bytes": INTEGER, "max_items": INTEGER, "required_keys": ARRAY, "ttl_seconds": INTEGER}, ["query"]),
    "context_validate": ("Check a context generation.", "contexts/{context_id}/validate",
                         {"context_id": STRING, "generation": INTEGER}, ["context_id", "generation"]),
    "context_refresh": ("Refresh an authorized context.", "contexts/{context_id}/refresh",
                        {"context_id": STRING, "generation": INTEGER}, ["context_id", "generation"]),
    "evidence_register": ("Register evidence. Scope defaults to private.", "evidence",
                          {"quote": STRING, "source": STRING, "scope": STRING}, ["quote", "source"]),
    "evidence_read": ("Read authorized evidence.", "evidence/{evidence_id}/read",
                      {"evidence_id": STRING}, ["evidence_id"]),
    "memory_history": ("Read authorized memory history.", "memories/{memory_id}/history",
                       {"memory_id": STRING}, ["memory_id"]),
    "memory_publish": ("Publish a version of a memory.", "memories",
                       {"key": STRING, "assertion": STRING, "evidence_id": STRING,
                        "scope": STRING, "expected_revision_id": STRING, "depends_on": ARRAY, "lesson": {"type": "object"}},
                       ["key", "assertion", "evidence_id"]),
    "task_create": ("Create a workspace task.", "tasks",
                    {"title": STRING, "requires_tasks": ARRAY, "labels": ARRAY}, ["title"]),
    "task_list": ("Discover visible tasks by state. Defaults to open tasks.", "tasks/list",
                  {"state": STRING, "limit": INTEGER, "after": STRING, "label": STRING}, []),
    "task_claim": ("Claim a task at a known generation.", "tasks/{task_id}/claim",
                   {"task_id": STRING, "expected_generation": INTEGER, "lease_seconds": INTEGER, "assignee": STRING},
                   ["task_id", "expected_generation"]),
    "task_renew": ("Extend an unexpired assignment lease.", "tasks/{task_id}/renew",
                   {"task_id": STRING, "expected_generation": INTEGER, "lease_seconds": INTEGER},
                   ["task_id", "expected_generation", "lease_seconds"]),
    "task_read": ("Read current task state.", "tasks/{task_id}/read", {"task_id": STRING}, ["task_id"]),
    "task_artifacts": ("Read current task artifact references.", "tasks/{task_id}/artifacts",
                       {"task_id": STRING}, ["task_id"]),
    "task_contribute": ("Commit a task contribution atomically.", "tasks/{task_id}/contribute",
                        {"task_id": STRING, "expected_generation": INTEGER, "artifacts": ARRAY,
                         "memories": ARRAY, "requires_artifacts": ARRAY, "complete": BOOLEAN,
                         "verification_receipt": STRING, "no_unfinished_tasks_with_labels": ARRAY},
                        ["task_id", "expected_generation"]),
}
WRITES = {"evidence_register", "memory_publish", "task_create", "task_claim", "task_contribute"}


def list_tools():
    for name, (description, _, properties, required) in TOOLS.items():
        properties = dict(properties)
        if name in WRITES:
            properties["operation_id"] = STRING
        yield {"name": name, "description": description,
               "inputSchema": {"type": "object", "properties": properties,
                               "required": required, "additionalProperties": False}}


class Bridge:
    def __init__(self, url, workspace, token, ca_file=None):
        parsed = urlsplit(url)
        if parsed.scheme != "https" and (
            parsed.scheme != "http" or parsed.hostname not in {"localhost", "127.0.0.1", "::1"}
        ):
            raise ValueError("Use HTTPS or a loopback HTTP service")
        if (not parsed.hostname or parsed.username is not None or parsed.query or parsed.fragment
                or not re.fullmatch(r"[\w.-]+", workspace, re.ASCII) or workspace in {".", ".."}):
            raise ValueError("Invalid endpoint or workspace")
        self.base = f"{url.rstrip('/')}/v1/workspaces/{quote(workspace, safe='')}"
        self.token = token
        if ca_file:
            if parsed.scheme != "https":
                raise ValueError("TEAM_CA_FILE requires HTTPS")
            context = ssl.create_default_context()
            context.load_verify_locations(cafile=ca_file)
            self.opener = build_opener(NoRedirect(), HTTPSHandler(context=context))
        else:
            self.opener = build_opener(NoRedirect())

    def call(self, params):
        name = params.get("name")
        args = params.get("arguments", {})
        if not isinstance(name, str) or name not in TOOLS or not isinstance(args, dict):
            raise ValueError
        _, route, fields, required = TOOLS[name]
        args = args.copy()
        allowed = fields.keys() | ({"operation_id"} if name in WRITES else set())
        if args.keys() - allowed or set(required) - args.keys():
            raise ValueError
        for key in re.findall(r"\{(\w+)\}", route):
            identifier = args.pop(key)
            if not isinstance(identifier, str) or not re.fullmatch(r"[0-9a-f]{32}", identifier):
                raise ValueError
            route = route.replace("{" + key + "}", identifier)
        headers = {"Authorization": f"Bearer {self.token}", "Content-Type": "application/json"}
        operation = args.pop("operation_id", None)
        if operation is not None:
            if not isinstance(operation, str) or not re.fullmatch(r"[!-~]{1,128}", operation):
                raise ValueError
            headers["Idempotency-Key"] = operation
        request = Request(f"{self.base}/{route}", encode(args).encode(), headers, method="POST")
        failed = False
        try:
            with self.opener.open(request, timeout=10) as response:
                data = json.load(response)
        except HTTPError as error:
            with error:
                try:
                    data = json.load(error)
                except (ValueError, OSError):
                    data = {"error": "http_error", "status": error.code}
            failed = True
        except (URLError, ValueError, OSError):
            data = {"error": "service_unavailable"}
            failed = True
        return {"content": [{"type": "text", "text": encode(data)}],
                "structuredContent": data, "isError": failed}


def run(bridge, source, destination):
    initialized = False
    ready = False

    def send(id_, **body):
        destination.write(encode({"jsonrpc": "2.0", "id": id_, **body}) + "\n")
        destination.flush()

    while line := source.readline(65537):
        if len(line) > 65536:
            return
        try:
            request = json.loads(line)
            if not isinstance(request, dict) or request.get("jsonrpc") != "2.0":
                raise ValueError
        except (ValueError, RecursionError):
            send(None, error={"code": -32700, "message": "Invalid request"})
            continue
        method = request.get("method")
        if "id" not in request:
            if method == "notifications/initialized" and initialized:
                ready = True
            continue
        request_id = request["id"]
        params = request.get("params", {})
        if method == "initialize" and isinstance(params, dict) and not initialized:
            version = params.get("protocolVersion")
            if version not in ("2024-11-05", "2025-03-26", "2025-06-18", "2025-11-25"):
                version = "2025-11-25"
            initialized = True
            send(request_id, result={"protocolVersion": version, "capabilities": {"tools": {}},
                                     "serverInfo": {"name": "quotemem-team", "version": "0.1.0"}})
        elif method == "ping":
            send(request_id, result={})
        elif not ready:
            send(request_id, error={"code": -32002, "message": "Server not initialized"})
        elif method == "tools/list":
            send(request_id, result={"tools": list(list_tools())})
        elif method == "tools/call" and isinstance(params, dict):
            try:
                send(request_id, result=bridge.call(params))
            except (ValueError, UnicodeError, RecursionError):
                send(request_id, error={"code": -32602, "message": "Invalid tool arguments"})
        else:
            send(request_id, error={"code": -32601, "message": "Method not found"})


def main():
    try:
        workspace, token = os.environ["TEAM_WORKSPACE"], os.environ["TEAM_TOKEN"]
        bridge = Bridge(os.environ.get("TEAM_URL", "http://127.0.0.1:8770"),
                        workspace, token, os.environ.get("TEAM_CA_FILE"))
    except KeyError:
        sys.exit("Set TEAM_WORKSPACE and TEAM_TOKEN")
    except ValueError:
        sys.exit("Check TEAM_URL, TEAM_WORKSPACE and TEAM_CA_FILE")
    except OSError:
        sys.exit("Could not load the CA certificate in TEAM_CA_FILE")
    run(bridge, sys.stdin, sys.stdout)


if __name__ == "__main__":
    main()
