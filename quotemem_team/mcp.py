"""Stdio MCP adapter for one credential-bound workspace."""

import json
import os
import re
import sys
from urllib.error import HTTPError, URLError

from .client import WorkspaceClient
from .store import encode

STRING = {"type": "string"}
INTEGER = {"type": "integer"}
ARRAY = {"type": "array"}
BOOLEAN = {"type": "boolean"}

TOOLS = {
    "workspace_identity": ("Identify the authenticated workspace, principal and role.", "identity", {}, []),
    "room_list": ("List rooms in your current audience.", "rooms/list", {}, []),
    "memory_room_intake": ("Submit a work record for policy-aware Room sharing. Reuse the operation ID on retry.",
                           "rooms/{room_id}/intake",
                           {"room_id": STRING, "record": STRING, "source": STRING, "task_id": STRING,
                            "task_context": STRING, "evidence_ids": ARRAY, "private_only": BOOLEAN},
                           ["room_id", "record", "operation_id"]),
    "memory_room_intake_read": ("Read the exact preview for a Room intake.",
                               "rooms/{room_id}/intake/{intake_id}/read",
                               {"room_id": STRING, "intake_id": STRING}, ["room_id", "intake_id"]),
    "context_build": ("Build an authorized context.", "contexts",
                      {"query": STRING, "task_id": STRING, "room_id": STRING, "budget_bytes": INTEGER, "max_items": INTEGER,
                       "required_keys": ARRAY, "ttl_seconds": INTEGER, "shared_only": BOOLEAN}, ["query"]),
    "context_validate": ("Check a context generation.", "contexts/{context_id}/validate",
                         {"context_id": STRING, "generation": INTEGER}, ["context_id", "generation"]),
    "context_refresh": ("Refresh an authorized context.", "contexts/{context_id}/refresh",
                        {"context_id": STRING, "generation": INTEGER}, ["context_id", "generation"]),
    "memory_state": ("Read Room history at a sequence. Use principal for a member's own records, speaker and "
                     "session_id for attributed chat. An imported name is not an authenticated identity.",
                     "states", {"room_id": STRING, "key": STRING, "at_seq": INTEGER, "principal": STRING,
                                "speaker": STRING, "session_id": STRING,
                                "keys": ARRAY, "limit": INTEGER, "history": BOOLEAN}, ["room_id"]),
    "memory_handoff": ("Omit key to list recent decisions. Supply key for history, reason, roles and linked sources. "
                       "An unresolved owner must stay unknown.", "handoffs/read",
                       {"room_id": STRING, "key": STRING, "at_seq": INTEGER, "history_limit": INTEGER},
                       ["room_id"]),
    "memory_handoff_capture": ("Only when asked, submit a short explicit decision in the user's exact words. "
                               "Generates a private draft for the member to review in Shared memory.",
                               "handoffs/capture", {"room_id": STRING, "text": STRING}, ["room_id", "text"]),
    "memory_handoff_propose": ("Propose an exact decision quote for human review. Pass evidence_id or record and "
                               "source. Use one labeled line each for Decision and optional Reason, Owner, Backup, "
                               "Reviewer, Announcer. Omit unknown roles. Only allow declared evidence with permission.",
                               "handoffs/propose", {"room_id": STRING, "key": STRING, "record": STRING,
                               "source": STRING, "evidence_id": STRING, "expected_revision_id": STRING,
                               "allow_declared": BOOLEAN, "depends_on": ARRAY}, ["room_id", "key", "operation_id"]),
    "evidence_register": ("Register evidence. Scope defaults to private.", "evidence",
                          {"quote": STRING, "source": STRING, "scope": STRING, "evidence_mode": STRING},
                          ["quote", "source"]),
    "evidence_read": ("Read authorized evidence.", "evidence/{evidence_id}/read",
                      {"evidence_id": STRING}, ["evidence_id"]),
    "evidence_restrict": ("Restrict a shared evidence binding to its owner.", "evidence/{evidence_id}/restrict",
                          {"evidence_id": STRING}, ["evidence_id"]),
    "evidence_withdraw": ("Withdraw local evidence and invalidate dependent memories.",
                          "evidence/{evidence_id}/withdraw", {"evidence_id": STRING}, ["evidence_id"]),
    "memory_history": ("Read authorized memory history.", "memories/{memory_id}/history",
                       {"memory_id": STRING}, ["memory_id"]),
    "memory_publish": ("Write a private version or propose a shared version for confirmation.", "memories",
                       {"key": STRING, "assertion": STRING, "evidence_id": STRING,
                        "scope": STRING, "kind": STRING, "allow_declared": BOOLEAN,
                        "source_revision_id": STRING, "evidence_mode": STRING,
                        "expected_revision_id": STRING, "depends_on": ARRAY, "lesson": {"type": "object"}},
                       ["key"]),
    "memory_confirm": ("Confirm the exact proposed shared version after human approval.",
                       "memories/{revision_id}/confirm", {"revision_id": STRING}, ["revision_id"]),
    "memory_withdraw": ("Withdraw the exact version and invalidate its derived memories.",
                        "memories/{revision_id}/withdraw", {"revision_id": STRING}, ["revision_id"]),
    "proposal_create": ("Propose a task with team-visible evidence.", "proposals",
                        {"title": STRING, "evidence_id": STRING}, ["title", "evidence_id"]),
    "proposal_adopt": ("Adopt a proposal as a shared task. Requires a workspace administrator.",
                       "proposals/{proposal_id}/adopt", {"proposal_id": STRING}, ["proposal_id"]),
    "lesson_feedback": ("Record a task outcome against an exact lesson revision.",
                        "lessons/{revision_id}/feedback",
                        {"revision_id": STRING, "task_id": STRING, "evidence_id": STRING, "outcome": STRING},
                        ["revision_id", "task_id", "evidence_id", "outcome"]),
    "lesson_feedback_read": ("Read authorized outcomes for a lesson revision.",
                             "lessons/{revision_id}/feedback/read", {"revision_id": STRING}, ["revision_id"]),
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
DEDUPLICATED_WRITES = {
    "memory_handoff_propose",
    "evidence_register", "memory_publish", "proposal_create", "proposal_adopt", "lesson_feedback",
    "task_create", "task_claim", "task_contribute", "memory_room_intake",
}


def list_tools():
    for name, (description, _, properties, required) in TOOLS.items():
        properties = dict(properties)
        if name in DEDUPLICATED_WRITES:
            properties["operation_id"] = STRING
        tool = {"name": name, "description": description,
                "inputSchema": {"type": "object", "properties": properties,
                                "required": required, "additionalProperties": False}}
        if name in {"evidence_restrict", "evidence_withdraw"}:
            tool["annotations"] = {"destructiveHint": True, "idempotentHint": True, "openWorldHint": False}
        yield tool


class Bridge(WorkspaceClient):
    def call(self, params):
        name = params.get("name")
        args = params.get("arguments", {})
        if not isinstance(name, str) or name not in TOOLS or not isinstance(args, dict):
            raise ValueError
        _, route, fields, required = TOOLS[name]
        args = args.copy()
        allowed = fields.keys() | ({"operation_id"} if name in DEDUPLICATED_WRITES else set())
        if args.keys() - allowed or set(required) - args.keys():
            raise ValueError
        for key in re.findall(r"\{(\w+)\}", route):
            identifier = args.pop(key)
            pattern = r"[a-z][a-z0-9_-]{0,31}" if key == "room_id" else r"[0-9a-f]{32}"
            if not isinstance(identifier, str) or not re.fullmatch(pattern, identifier):
                raise ValueError
            route = route.replace("{" + key + "}", identifier)
        operation = args.pop("operation_id", None)
        failed = False
        try:
            data = self.post(route, args, operation_id=operation, timeout=35 if name == "memory_room_intake" else 10)
        except HTTPError as error:
            with error:
                try:
                    data = json.load(error)
                except (ValueError, OSError):
                    data = {"error": "http_error", "status": error.code}
            failed = True
        except (URLError, json.JSONDecodeError, OSError):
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
                                     "serverInfo": {"name": "quotemem-team", "version": "0.4.0"}})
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
