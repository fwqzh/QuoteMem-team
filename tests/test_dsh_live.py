"""Run the DSH MCP bundle against a local workspace and scripted Messages API."""

import json
import os
import shlex
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from quotemem_team.__main__ import handler
from quotemem_team.client import WorkspaceClient
from quotemem_team.store import Store


ROOT = Path(__file__).resolve().parents[1]


def result_content(block):
    content = block["content"]
    if not isinstance(content, str):
        content = "".join(part["text"] for part in content if part["type"] == "text")
    try:
        return json.loads(content.removeprefix("Error: "))
    except json.JSONDecodeError:
        return {"fixture_tool_error": content}


class ScriptedDshModel(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if hasattr(self.server, "requests"):
            self.server.requests.append(body)
        tools = {tool["name"] for tool in body.get("tools", [])}
        prefix = getattr(self.server, "tool_prefix", "mcp__quotemem-team__")
        results = [result_content(block) for message in body["messages"] for block in message["content"]
                   if isinstance(block, dict) and block["type"] == "tool_result"
                   and block["tool_use_id"].startswith("toolu_quotemem_")]
        plan = self.server.plan
        requested = len(results)
        if (requested < len(plan) and prefix + plan[requested][0] in tools
                and not any("fixture_tool_error" in result for result in results)):
            if hasattr(self.server, "before_tool"):
                self.server.before_tool()
            tool, arguments = plan[requested]
            if callable(arguments):
                arguments = arguments(results)
            block = {"type": "tool_use", "id": f"toolu_quotemem_{requested}", "name": prefix + tool, "input": {}}
            delta = {"type": "input_json_delta", "partial_json": json.dumps(arguments)}
            reason = "tool_use"
        else:
            block = {"type": "text", "text": ""}
            answer = self.server.answer(body) if hasattr(self.server, "answer") else "Fixture finished."
            delta = {"type": "text_delta", "text": answer}
            reason = "end_turn"
        events = [
            {"type": "message_start", "message": {"type": "message", "role": "assistant",
             "content": [], "stop_reason": None, "stop_sequence": None, "id": "msg_quotemem_fixture",
             "model": body["model"], "usage": {"input_tokens": 20, "output_tokens": 0}}},
            {"type": "content_block_start", "index": 0, "content_block": block},
            {"type": "content_block_delta", "index": 0, "delta": delta},
            {"type": "content_block_stop", "index": 0},
            {"type": "message_delta", "delta": {"stop_reason": reason, "stop_sequence": None},
             "usage": {"output_tokens": 8}},
            {"type": "message_stop"},
        ]
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        for event in events:
            self.wfile.write(f"event: {event['type']}\ndata: {json.dumps(event)}\n\n".encode())


@unittest.skipUnless(os.environ.get("DSH_BIN") and os.name == "posix",
                     "set DSH_BIN to an installed DeepSeek Harness CLI executable")
class LiveDshTest(unittest.TestCase):
    def start(self, factory):
        server = ThreadingHTTPServer(("127.0.0.1", 0), factory)
        worker = threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True)
        worker.start()
        self.addCleanup(worker.join)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return server, f"http://127.0.0.1:{server.server_port}"

    def test_installed_mcp_bundle_checks_all_four_room_properties(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        database = folder / "team-authority"
        _, endpoint = self.start(handler(Store(database)))
        model, provider = self.start(ScriptedDshModel)
        joined = subprocess.check_output(
            [sys.executable, "-m", "quotemem_team", "--data-dir", str(database), "join", "demo", "--url", endpoint,
             "--members", "alice:admin", "bob:member", "carol:member"], cwd=ROOT, text=True, timeout=10,
        )
        entries = {entry["principal"]: entry for entry in map(json.loads, joined.splitlines())}
        bundle = Path(entries["alice"]["dsh_bundle"])

        launcher = folder / "quotemem-team-mcp"
        launcher.write_text(f"#!/bin/sh\nexec {shlex.quote(sys.executable)} -m quotemem_team.mcp\n")
        launcher.chmod(0o700)
        env = {"PATH": str(folder) + os.pathsep + os.environ["PATH"], "PYTHONPATH": str(ROOT),
               "DSH_HOME": str(folder / "home"), "DSH_AGENTS_HOME": str(folder / "agents"),
               "DSH_TELEMETRY_DISABLED": "1", "DEEPSEEK_API_KEY": "fixture-model-key", "DEEPSEEK_BASE_URL": provider}
        installed = subprocess.run([os.environ["DSH_BIN"], "plugin", "--profile", "headless", "add", "--offline", bundle],
                                   cwd=folder, env=env, text=True, capture_output=True, timeout=40)
        self.assertEqual(installed.returncode, 0, installed.stderr)

        def run(principal, *plan):
            model.plan = (("workspace_identity", {}), *plan)
            config = entries[principal]["mcp_config"]["env"]
            outcome = subprocess.run([os.environ["DSH_BIN"], "--profile", "headless", "--json", "--approval-policy", "never",
                                      "Run the isolated QuoteMem acceptance fixture."],
                                     cwd=folder, env={**env, **config}, text=True, capture_output=True, timeout=50)
            self.assertEqual(outcome.returncode, 0, outcome.stderr.replace(config["TEAM_TOKEN"], "[redacted]"))
            events = [json.loads(line) for line in outcome.stdout.splitlines()]
            tool_events = [event for event in events if event["type"] == "tool_result"]
            self.assertEqual(len(tool_events), len(model.plan), tool_events)
            result = [result_content({"content": event["result"]}) for event in tool_events]
            self.assertEqual(result[0]["principal"], principal)
            return result[1:]

        alice = WorkspaceClient(endpoint, "demo", entries["alice"]["token"])
        alice.post("rooms", {"room_id": "backend"})
        alice.post("rooms/backend/members", {"principal": "bob", "role": "member"})
        scope = "room:backend"
        quote = {"scope": scope, "quote": "Migration ready", "source": "fixture:source", "evidence_mode": "quote"}
        proposal = {"scope": scope, "key": "migration", "assertion": "migration approved",
                    "kind": "decision", "allow_declared": True}
        evidence, root, accepted, derived, _ = run(
            "alice", ("evidence_register", quote),
            ("memory_publish", lambda result: {**proposal, "evidence_id": result[1]["evidence_id"]}),
            ("memory_confirm", lambda result: {"revision_id": result[2]["revision_id"]}),
            ("memory_publish", lambda result: {**proposal, "key": "migration-review", "evidence_id": result[1]["evidence_id"],
                                               "depends_on": [result[2]["revision_id"]]}),
            ("memory_confirm", lambda result: {"revision_id": result[4]["revision_id"]}),
        )
        self.assertEqual((root["state"], accepted["state"]), ("proposed", "confirmed"))
        query = {"query": "migration"}
        view, source = run("bob", ("context_build", query), ("evidence_read", evidence))
        shared = {root["revision_id"], derived["revision_id"]}
        self.assertEqual({item["revision_id"] for item in view["items"]}, shared)
        self.assertEqual(source["quote"], quote["quote"])

        hidden, history, proof, missing = run("carol", ("context_build", query),
                                             ("memory_history", {"memory_id": root["memory_id"]}),
                                             ("evidence_read", evidence),
                                             ("evidence_read", {"evidence_id": "0" * 32}))
        self.assertEqual(hidden["items"], [])
        self.assertEqual(history, proof)
        self.assertEqual(proof, missing)
        self.assertEqual(missing, {"error": "not_found"})

        private_source = alice.post("evidence", {"quote": "PRIVATE_NOTE", "source": "fixture:private"})
        private = alice.post("memories", {**private_source, "key": "migration-private", "assertion": "migration PRIVATE_NOTE"})
        run("alice", ("memory_withdraw", {"revision_id": root["revision_id"]}))
        refreshed, private_history = run("bob", ("context_refresh", {"context_id": view["context_id"],
                                                                    "generation": view["generation"]}),
                                         ("memory_history", {"memory_id": private["memory_id"]}))
        self.assertEqual(set(refreshed["remove"]), shared)
        self.assertEqual(refreshed["order"], [])
        self.assertEqual(private_history, missing)

    def test_native_bundle_replaces_shared_context_in_the_model_request(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        store = Store(folder / "team-authority")
        author = store.member("demo", "alice", "admin")
        recipient = store.member("demo", "bob", "member")
        _, endpoint = self.start(handler(store))
        model, provider = self.start(ScriptedDshModel)
        model.plan = ()
        model.requests = []
        marker = "FREEZE_GATEWAY_BUILD"
        model.answer = lambda body: ("Freeze the gateway build." if marker in json.dumps(body["messages"])
                                     else "No current decision.")
        client = WorkspaceClient(endpoint, "demo", author)
        client.post("rooms", {"room_id": "backend"})
        client.post("rooms/backend/members", {"principal": "bob", "role": "member"})
        evidence = client.post("evidence", {"scope": "room:backend", "source": "native:local", "quote": marker})
        proposed = client.post("memories", {**evidence, "scope": "room:backend", "key": "gateway-freeze", "kind": "decision",
                                            "assertion": marker, "allow_declared": True})
        revision = proposed["revision_id"]
        client.post(f"memories/{revision}/confirm", {})
        bob = WorkspaceClient(endpoint, "demo", recipient)
        private = bob.post("evidence", {"source": "native:private", "quote": "PRIVATE_MARKER"})
        bob.post("memories", {**private, "key": "private", "assertion": "PRIVATE_MARKER"})
        env = {"PATH": os.environ["PATH"], "DSH_HOME": str(folder / "home"), "DSH_AGENTS_HOME": str(folder / "agents"),
               "DSH_TELEMETRY_DISABLED": "1", "DEEPSEEK_API_KEY": "fixture-model-key", "DEEPSEEK_BASE_URL": provider,
               "TEAM_URL": endpoint, "TEAM_WORKSPACE": "demo", "TEAM_TOKEN": recipient}

        def dsh(*arguments):
            process = subprocess.run([os.environ["DSH_BIN"], *arguments], cwd=folder, env=env, text=True,
                                     capture_output=True, timeout=40)
            self.assertEqual(process.returncode, 0, process.stderr.replace(recipient, "[redacted]"))
            return process.stdout

        bundle = ROOT / "quotemem_team/dsh_native"
        dsh("plugin", "--profile", "headless", "add", "--offline", bundle)
        query = "团队现在定了什么？"
        first = [json.loads(line) for line in dsh("--profile", "headless", "--json", query).splitlines()]
        self.assertEqual(first[-1]["text"], "Freeze the gateway build.")
        self.assertFalse(any(event["type"] == "tool_call" for event in first))
        client.post(f"memories/{revision}/withdraw", {})
        session = first[0]["sessionId"]
        second = [json.loads(line) for line in dsh("--profile", "headless", "--json", "--session-id", session, query).splitlines()]
        self.assertEqual(second[-1]["text"], "No current decision.")
        native = [body for body in model.requests if any(tool["name"] == "memory_context" for tool in body.get("tools", []))]
        self.assertEqual(len(native), 2)
        wire = [json.dumps(body["messages"], ensure_ascii=False) for body in native]
        self.assertEqual([payload.count("[QuoteMem-team shared memory]") for payload in wire], [1, 1])
        self.assertEqual([marker in payload for payload in wire], [True, False])
        self.assertFalse(any("PRIVATE_MARKER" in payload for payload in wire))
        audit = client.post(f"memories/{revision}/readers", {})["items"]
        self.assertEqual([receipt["principal"] for receipt in audit], ["bob"])

        second_marker = "MOVE_TO_CANARY_CLUSTER"
        replacement = client.post("memories", {**evidence, "scope": "room:backend", "key": "gateway-canary",
                                               "assertion": second_marker, "kind": "decision", "allow_declared": True})
        replacement_id = replacement["revision_id"]
        client.post(f"memories/{replacement_id}/confirm", {})
        model.requests.clear()
        model.tool_prefix = ""
        model.plan = (("memory_context", {"query": query}),)
        model.before_tool = lambda: client.post(f"memories/{replacement_id}/withdraw", {})
        continuing = [json.loads(line) for line in dsh("--profile", "headless", "--json", query).splitlines()]
        self.assertEqual(sum(event["type"] == "tool_call" for event in continuing), 1)
        within_turn = [json.dumps(request["messages"]) for request in model.requests
                       if any(tool["name"] == "memory_context" for tool in request.get("tools", []))]
        self.assertEqual([second_marker in payload for payload in within_turn], [True, False])
        self.assertTrue(all(payload.count("[QuoteMem-team shared memory]") == 1 for payload in within_turn))
