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
                and (getattr(self.server, "plain_results", False)
                     or not any("fixture_tool_error" in result for result in results))):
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

    def test_automatic_fix_reaches_another_isolated_dsh(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        store = Store(folder / "team-authority")
        self.addCleanup(store.close)
        alice = store.member("demo", "alice", "admin")
        bob = store.member("demo", "bob", "member")
        received_paths = []

        class Trace(handler(store)):
            def do_POST(self):
                received_paths.append(self.path)
                super().do_POST()

        _, endpoint = self.start(Trace)
        client = WorkspaceClient(endpoint, "demo", alice)
        client.post("rooms", {"room_id": "backend"})
        client.post("rooms/backend/members", {"principal": "bob", "role": "member"})
        model, provider = self.start(ScriptedDshModel)
        model.tool_prefix = ""
        model.requests = []

        def run(name, token, task, *, guard=False, blocked=False, choice=None):
            root = folder / name
            root.mkdir(exist_ok=True)
            env = {"PATH": os.environ["PATH"], "DSH_HOME": str(root / "home"), "DSH_AGENTS_HOME": str(root / "agents"),
                   "DSH_TELEMETRY_DISABLED": "1", "DEEPSEEK_API_KEY": "fixture-key", "DEEPSEEK_BASE_URL": provider,
                   "TEAM_URL": endpoint, "TEAM_WORKSPACE": "demo", "TEAM_TOKEN": token, "TEAM_ROOM_ID": "backend",
                   "TEAM_AUTO_LESSONS": "1"}
            if guard:
                env["TEAM_DECISION_GUARD"] = "1"
            bundles = [ROOT / "quotemem_team/dsh_native"]
            if choice is not None:
                # Answer the real DSH question waterfall without a desktop.
                responder = root / "test-responder"
                responder.mkdir()
                (responder / "package.json").write_text(json.dumps({
                    "name": "@local/team-test-responder", "type": "module", "version": "1.0.0",
                    "exports": {".": "./index.js"}, "dsh": {"bundle": {"patch": "./cordis.patch.yml"}},
                }))
                (responder / "cordis.patch.yml").write_text(
                    "- insert:\n    - id: team-test-responder\n      name: '@local/team-test-responder'\n")
                (responder / "index.js").write_text("""
export function apply(ctx) {
  ctx.on('user-questions/request', async ({ questions: [q] }, next) => {
    if (q.id !== 'team-decision') return next();
    return { answers: [{ id: q.id, selected: [q.options[CHOICE].label] }] };
  });
}
""".replace("CHOICE", str(choice)))
                bundles.append(responder)
            commands = [["plugin", "--profile", "headless", "add", "--offline", path] for path in bundles]
            commands.append(["--profile", "headless", "--permission-mode", "workspace-write", "--json", task])
            for command in commands:
                result = subprocess.run([os.environ["DSH_BIN"], *command], cwd=root, env=env, text=True,
                                        capture_output=True, timeout=45)
                if blocked and command[0] == "--profile":
                    self.assertIn("blocked", result.stdout, result.stderr.replace(token, "[redacted]"))
                else:
                    self.assertEqual(result.returncode, 0, result.stderr.replace(token, "[redacted]"))
            return result.stdout

        model.plain_results = True
        model.plan = (("write", {"file_path": "normalize.js", "content": "module.exports = s => s.trim()\n"}),
                      ("bash", {"command": "node --test normalize.test.js", "description": "Test whitespace handling"}))
        model.answer = lambda body: "Local details omitted.\nIssue: whitespace mismatch\nFix: trim before lookup\nVerification: tests passed"
        test = "require('node:test')('trim', () => require('node:assert').equal(require('./normalize')(' a '), 'a'))"
        # The test exists before the agent writes the implementation.
        (folder / "alice").mkdir()
        (folder / "alice/normalize.test.js").write_text(test)
        output = run("alice", alice, "Fix the whitespace mismatch in normalize.js and run the tests.")
        self.assertIn("three short plain lines", json.dumps(model.requests[-1]["messages"]), output)
        items = client.post("memories/mine", {})["items"]
        self.assertEqual(len(items), 1, output)
        model.requests.clear()
        model.plan = ()
        model.answer = lambda body: "Done"
        run("bob", bob, "whitespace mismatch")
        received = json.dumps(model.requests[0]["messages"])
        self.assertIn("trim before lookup", received)
        self.assertNotIn("Local details omitted", received)
        self.assertNotIn("normalize.test.js", received)
        self.assertNotIn("three short plain lines", received)

        def cards(name):
            # Check the real host projection sent to the input dock, without
            # assuming a particular checkpoint wrapper or session identifier.
            def visit(obj):
                if isinstance(obj, dict):
                    if "quoteMemCards" in obj:
                        yield from obj["quoteMemCards"]["val"]["items"]
                    else:
                        for val in obj.values():
                            yield from visit(val)
                elif isinstance(obj, list):
                    for val in obj:
                        yield from visit(val)
            cache = folder / name / "home/storages/session_projcache"
            return [card for path in cache.rglob("*.json") for card in visit(json.loads(path.read_text()))]

        self.assertEqual(cards("alice")[0]["kind"], "shared")
        self.assertEqual(cards("bob"), [])
        received_paths.clear()
        run("sensitive", alice, "Check this api_key=synthetic-example")
        self.assertEqual(received_paths, [])
        private, = cards("sensitive")
        self.assertEqual(private["kind"], "sensitive")
        self.assertNotIn("synthetic-example", json.dumps(private))
        run("decision", alice, "【gateway】最终决定周五上线。")
        draft, = client.post("handoffs/drafts/list", {"room_id": "backend"})["items"]
        card, = cards("decision")
        self.assertEqual((card["kind"], card["id"]), ("decision", draft["draft_id"]))
        run("policy", alice, "缓存统一改用 Caffeine，因为降低运维成本。", guard=True)
        notice, = cards("policy")
        self.assertEqual(notice["kind"], "decision")
        client.post("handoffs/drafts/" + notice["id"] + "/confirm", {"room_id": "backend"})
        received_paths.clear()
        model.requests.clear()
        run("conflict", bob, "帮我给订单服务接入 Redis 缓存", guard=True, blocked=True)
        self.assertTrue(any(url.endswith("/handoffs/check") for url in received_paths))
        self.assertEqual(model.requests, [])
        run("allowed", bob, "帮我给订单服务接入 Caffeine 缓存", guard=True)
        self.assertTrue(model.requests)
        for option, expected in enumerate(("Caffeine", "Redis")):
            model.requests.clear()
            received_paths.clear()
            run(f"choice-{option}", bob, "帮我给订单服务接入 Redis 缓存", guard=True, choice=option)
            self.assertEqual(sum(url.endswith("/handoffs/check") for url in received_paths), 2)
            self.assertIn(f"帮我给订单服务接入 {expected} 缓存", json.dumps(model.requests[0]["messages"], ensure_ascii=False))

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
        calendar = client.post("evidence", {"scope": "room:backend", "source": "native:calendar",
                                            "quote": "SOLAR_CALENDAR_ONLY"})
        unrelated = client.post("memories", {**calendar, "scope": "room:backend", "key": "calendar",
                                             "kind": "decision", "assertion": "SOLAR_CALENDAR_ONLY",
                                             "allow_declared": True})
        client.post(f"memories/{unrelated['revision_id']}/confirm", {})
        bob = WorkspaceClient(endpoint, "demo", recipient)
        private = bob.post("evidence", {"source": "native:private", "quote": "PRIVATE_MARKER"})
        bob.post("memories", {**private, "key": "private", "assertion": "PRIVATE_MARKER"})
        env = {"PATH": os.environ["PATH"], "DSH_HOME": str(folder / "home"), "DSH_AGENTS_HOME": str(folder / "agents"),
               "DSH_TELEMETRY_DISABLED": "1", "DEEPSEEK_API_KEY": "fixture-model-key", "DEEPSEEK_BASE_URL": provider,
               "TEAM_URL": endpoint, "TEAM_WORKSPACE": "demo", "TEAM_TOKEN": recipient, "TEAM_ROOM_ID": "backend"}

        def dsh(*arguments):
            process = subprocess.run([os.environ["DSH_BIN"], *arguments], cwd=folder, env=env, text=True,
                                     capture_output=True, timeout=40)
            self.assertEqual(process.returncode, 0, process.stderr.replace(recipient, "[redacted]"))
            return process.stdout

        bundle = ROOT / "quotemem_team/dsh_native"
        dsh("plugin", "--profile", "headless", "add", "--offline", bundle)
        model.tool_prefix = ""
        model.plan = (("memory_state", {"keys": ["gateway-freeze"]}),)
        explicit = [json.loads(line) for line in dsh("--profile", "headless", "--json", "Check the current state.").splitlines()]
        details = next(result_content({"content": event["result"]}) for event in explicit if event["type"] == "tool_result")
        self.assertEqual(details["states"][0]["current"]["revision_id"], revision)
        note = bob.post("evidence", {"scope": "room:backend", "source": "native:review", "quote": "reviewed"})
        model.plan = (("memory_share", {"key": "review", "assertion": "reviewed", **note, "allow_declared": True}),)
        proposal = [json.loads(line) for line in dsh("--profile", "headless", "--json", "Share review status.").splitlines()]
        draft = next(result_content({"content": event["result"]}) for event in proposal if event["type"] == "tool_result")
        self.assertEqual(draft["state"], "proposed")
        own = bob.post("memories/mine", {})["items"]
        self.assertEqual(next(row["scope"] for row in own if row["revision_id"] == draft["revision_id"]), "room:backend")
        model.plan = (("memory_handoff_propose", {"key": "handover", "source": "meeting",
                       "record": "决定：周五发布\n负责人：小李\n复核人：小吴",
                       "operation_id": "handover-1", "allow_declared": True}),)
        proposal = [json.loads(line) for line in dsh("--profile", "headless", "--json", "Share the handover.").splitlines()]
        draft = next(result_content({"content": event["result"]}) for event in proposal if event["type"] == "tool_result")
        self.assertEqual(draft["state"], "proposed")
        bob.post(f"memories/{draft['revision_id']}/confirm", {})
        model.plan = (("memory_handoff", {}), ("memory_handoff", {"key": "handover"}))
        check = [json.loads(line) for line in dsh("--profile", "headless", "--json", "Who owns handover?").splitlines()]
        listing, read = [result_content({"content": event["result"]}) for event in check if event["type"] == "tool_result"]
        self.assertEqual(listing["recent"][0]["key"], "handover")
        self.assertEqual(read["current"]["responsibility"]["owner"], "小李")
        model.plan = ()
        phrase = "【payroll】最终决定周一交付，由小陈负责。"
        room = {"room_id": "backend"}
        dsh("--profile", "headless", "--json", phrase)
        self.assertEqual(bob.post("handoffs/drafts/list", room)["items"], [])
        env["TEAM_HANDOFF_CAPTURE"] = "1"
        dsh("--profile", "headless", "--json", phrase)
        drafts = bob.post("handoffs/drafts/list", room)["items"]
        self.assertEqual(len(drafts), 1)
        self.assertEqual(drafts[0]["record"], "决定：周一交付\n负责人：小陈")
        self.assertIsNone(client.post("handoffs/read", dict(room, key="payroll"))["current"])
        self.assertFalse(client.post("handoffs/drafts/list", room)["items"])
        bob.post(f"handoffs/drafts/{drafts[0]['draft_id']}/confirm", room)
        self.assertEqual(client.post("handoffs/read", dict(room, key="payroll"))["current"]["decision"], "周一交付")
        model.requests.clear()
        query = "gateway 当前决定是什么？"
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
        self.assertEqual(["[QuoteMem-team current state]" in payload for payload in wire], [True, False])
        self.assertFalse(any("SOLAR_CALENDAR_ONLY" in payload for payload in wire))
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

    def test_dfx_native_intake_and_request_time_withdrawal(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        store = Store(folder / "authority")
        self.addCleanup(store.close)
        lead = store.member("demo", "lead", "admin")
        store.member("demo", "alice", "member")
        author = store.issue_credential("demo", "alice", "agent", "dsh-author")
        human = store.issue_credential("demo", "alice", "human", "review")
        reader = store.member("demo", "bob", "member")
        root = "DFX 连接池耗尽 ROOT_INTAKE_FIXTURE"
        private = "DFX 私有日志 PRIVATE_INTAKE_FIXTURE"
        src = None

        def classify(snapshot):
            self.assertEqual(snapshot["room"]["categories"], ["root_cause"])
            return [
                {"quote": root, "category": "root_cause", "action": "share", "audience": "room",
                 "support": src, "reason": "Room supports evidence-backed causes"},
                {"quote": private, "category": "raw_log", "action": "private", "audience": "room",
                 "support": None, "reason": "Raw logs are private"},
            ]

        _, endpoint = self.start(handler(store, classifier=classify))
        model, provider = self.start(ScriptedDshModel)
        model.requests = []
        model.tool_prefix = ""
        admin = WorkspaceClient(endpoint, "demo", lead)
        admin.post("rooms", {"room_id": "dfx", "position": {"categories": ["root_cause"]}})
        for principal in ("alice", "bob"):
            admin.post("rooms/dfx/members", {"principal": principal, "role": "member"})
        WorkspaceClient(endpoint, "demo", human).post("rooms/dfx/member-position/update", {
            "expected_version": 1,
            "profile": {"grants": {"root_cause": "room"}, "private_categories": ["raw_log"]},
            "reason": "Allow root cause only",
        })
        alice = WorkspaceClient(endpoint, "demo", author)
        src = WorkspaceClient(endpoint, "demo", human).post(
            "evidence", {"source": "dfx:analysis", "quote": root, "evidence_mode": "quote",
                                      "scope": "room:dfx"})["evidence_id"]
        env = {"PATH": os.environ["PATH"], "DSH_AGENTS_HOME": str(folder / "agents"),
               "DSH_TELEMETRY_DISABLED": "1", "DEEPSEEK_API_KEY": "fixture-model-key",
               "DEEPSEEK_BASE_URL": provider, "TEAM_URL": endpoint, "TEAM_WORKSPACE": "demo",
               "TEAM_ROOM_ID": "dfx"}

        def dsh(person, token, *arguments):
            process = subprocess.run([os.environ["DSH_BIN"], *arguments], cwd=folder,
                                     env={**env, "DSH_HOME": str(folder / person), "TEAM_TOKEN": token},
                                     text=True, capture_output=True, timeout=55)
            self.assertEqual(process.returncode, 0, process.stderr.replace(token, "[redacted]"))
            return process.stdout

        for person, token in (("alice", author), ("bob", reader)):
            dsh(person, token, "plugin", "--profile", "headless", "add", "--offline",
                ROOT / "quotemem_team/dsh_native")
        model.plan = (
            ("memory_room_position_read", {"member": True}),
            ("memory_room_position_propose", lambda results: {
                "member": True, "expected_version": results[0]["current"]["version"],
                "reason": "Keep logs private during DFX verification",
                "profile": {"private_categories": ["raw_log"], "grants": {"root_cause": "room"}},
            }),
            ("memory_room_intake", {"record": f"{root}\n{private}", "evidence_ids": [src],
                                    "operation_id": "dfx-native-write"}),
        )
        result = [json.loads(line) for line in dsh("alice", author, "--profile", "headless", "--json",
                                                   "Submit this DFX intake.").splitlines()]
        self.assertTrue(any(event["type"] == "tool_result" for event in result), result[-1])
        position = alice.post("rooms/dfx/member-position/read", {})
        self.assertEqual(position["current"]["version"], 2)
        proposal = next(row for row in position["versions"] if row["state"] == "proposed")
        self.assertEqual(proposal["profile"]["grants"], {"root_cause": "room"})
        bob = WorkspaceClient(endpoint, "demo", reader)
        view = bob.post("contexts", {"query": root, "room_id": "dfx"})
        self.assertEqual([item["assertion"] for item in view["items"]], [root])
        self.assertEqual(view["items"][0]["quote"], root)

        model.plan = ()
        model.requests.clear()
        model.answer = lambda body: ("DFX found." if root in json.dumps(body["messages"], ensure_ascii=False)
                                     else "DFX withdrawn.")
        before = [json.loads(line) for line in dsh("bob", reader, "--profile", "headless", "--json",
                                                   "DFX 连接池耗尽是什么？").splitlines()]
        self.assertEqual(before[-1]["text"], "DFX found.")
        alice.post(f"evidence/{src}/withdraw", {})
        session = before[0]["sessionId"]
        after = [json.loads(line) for line in dsh("bob", reader, "--profile", "headless", "--json", "--session-id",
                                                  session, "DFX 连接池耗尽是什么？").splitlines()]
        self.assertEqual(after[-1]["text"], "DFX withdrawn.")
        native = [json.dumps(body["messages"], ensure_ascii=False) for body in model.requests
                  if any(tool["name"] == "memory_room_intake" for tool in body.get("tools", []))]
        self.assertEqual([root in body for body in native], [True, False])
        self.assertEqual(["[QuoteMem-team current state]" in body for body in native], [True, False])
        self.assertTrue(all(private not in body for body in native))
