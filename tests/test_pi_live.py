"""Optional live Pi test using only local services and a scripted model."""

import json
import os
import select
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from contextlib import ExitStack
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from quotemem_team import publications, rooms
from quotemem_team.__main__ import handler
from quotemem_team.client import WorkspaceClient
from quotemem_team.store import Store


LAUNCHER = Path(__file__).resolve().parents[1] / "adapters/pi/connect.sh"


@unittest.skipUnless(os.name == "posix", "the shell launcher needs a POSIX terminal")
class PiLauncherTest(unittest.TestCase):
    def test_credential_prompt_disables_echo_before_input_and_restores_the_terminal(self):
        import termios

        with tempfile.TemporaryDirectory() as directory, ExitStack() as stack:
            stub = Path(directory) / "pi"
            stub.write_text('#!/bin/sh\n[ "$TEAM_TOKEN" = "test-device-credential" ]\n')
            stub.chmod(0o700)
            master, slave = os.openpty()
            stack.callback(os.close, master)
            stack.callback(os.close, slave)
            original_mode = termios.tcgetattr(slave)
            self.assertTrue(original_mode[3] & termios.ECHO)
            env = {**os.environ, "PI_BIN": str(stub), "TEAM_URL": "http://127.0.0.1:8770",
                   "TEAM_WORKSPACE": "demo", "TEAM_TOKEN": ""}
            with subprocess.Popen([LAUNCHER], env=env, stdin=slave, stdout=slave, stderr=slave) as process:
                try:
                    transcript = bytearray()
                    deadline = time.monotonic() + 5
                    while b"Device credential " not in transcript:
                        ready, _, _ = select.select([master], [], [], max(0, deadline - time.monotonic()))
                        self.assertTrue(ready, "launcher did not show the device credential prompt")
                        transcript.extend(os.read(master, 4096))
                    self.assertFalse(termios.tcgetattr(slave)[3] & termios.ECHO)
                    os.write(master, b"test-device-credential\n")
                    self.assertEqual(process.wait(timeout=5), 0)
                    while select.select([master], [], [], 0)[0]:
                        transcript.extend(os.read(master, 4096))
                    self.assertNotIn(b"test-device-credential", transcript)
                    self.assertEqual(termios.tcgetattr(slave), original_mode)
                finally:
                    if process.poll() is None:
                        process.kill()


@unittest.skipUnless(os.environ.get("PI_BIN"), "set PI_BIN to run against a real Pi executable")
class LivePiTest(unittest.TestCase):
    def test_pi_replaces_context_between_model_requests(self):
        pi = os.environ["PI_BIN"]
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name).resolve()
        config = root / "pi"
        config.mkdir()
        store = Store(root / "team.sqlite3")
        writer = store.member("demo", "author", "member")
        reader = store.member("demo", "reader", "member")
        with store.transaction(write=True) as db:
            author = store.authenticate(db, "demo", f"Bearer {writer}")
            room = rooms.list_rooms(db, author)["items"][0]["room_id"]
            rooms.set_room_member(db, author, room, "reader", "member")
            body = {"room_id": room, "source": "test", "key": "migration", "assertion": "migration FIRST_VALUE"}
            first = publications.publish(db, author, body)
            publications.manage(db, author, first["version_id"], confirm=True)
        requests = []
        case = self

        class Model(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                requests.append(payload["messages"])
                if len(requests) == 1:
                    receipt = call_mcp(writer, "memory_share", {
                        **body, "assertion": "migration SECOND_VALUE", "expected_version_id": first["version_id"],
                        "operation_id": "next-version",
                    })
                    call_mcp(writer, "memory_confirm", {"version_id": receipt["version_id"],
                                                        "operation_id": "approve-next"})
                    delta = {"role": "assistant", "tool_calls": [{
                        "index": 0, "id": "call_share", "type": "function",
                        "function": {"name": "memory_share", "arguments": json.dumps({
                            "key": "handoff", "assertion": "migration PENDING_VALUE",
                        })},
                    }]}
                    finish = "tool_calls"
                else:
                    delta = {"role": "assistant", "content": "complete"}
                    finish = "stop"
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                for output, reason in ((delta, None), ({}, finish)):
                    response = {"id": "fixture", "object": "chat.completion.chunk", "created": 0,
                                "model": "fixture", "choices": [{
                                    "index": 0, "delta": output, "finish_reason": reason,
                                }]}
                    self.wfile.write(("data: " + json.dumps(response) + "\n\n").encode())
                self.wfile.write(b"data: [DONE]\n\n")

        team = self.start(handler(store))

        def call_mcp(token, name, arguments):
            protocol = [
                {"id": 1, "method": "initialize", "params": {"protocolVersion": "2025-11-25"}},
                {"method": "notifications/initialized"},
                {"id": 2, "method": "tools/call", "params": {"name": name, "arguments": arguments}},
            ]
            bridge = subprocess.run(
                [sys.executable, "-m", "quotemem_team.mcp"], timeout=10, check=True,
                env={**os.environ, "TEAM_URL": team, "TEAM_WORKSPACE": "demo", "TEAM_TOKEN": token},
                input="".join(json.dumps({"jsonrpc": "2.0", **line}) + "\n" for line in protocol),
                capture_output=True, text=True,
            )
            _, receipt = map(json.loads, bridge.stdout.splitlines())
            case.assertFalse(receipt["result"]["isError"], receipt)
            return receipt["result"]["structuredContent"]

        provider = self.start(Model)
        listed = call_mcp(reader, "room_list", {})
        self.assertEqual([(item["room_id"], item["role"]) for item in listed["items"]], [(room, "member")])
        (config / "models.json").write_text(json.dumps({"providers": {"local": {
            "baseUrl": f"{provider}/v1", "api": "openai-completions", "apiKey": "fixture",
            "models": [{"id": "fixture"}],
        }}}))
        run = subprocess.run(
            [LAUNCHER, "--no-extensions", "--no-session", "--no-mcp", "--provider", "local",
             "--model", "fixture", "-p", "Share a migration handoff observation."],
            env={**os.environ, "PI_CODING_AGENT_DIR": str(config), "TEAM_URL": team,
                 "TEAM_WORKSPACE": "demo", "TEAM_TOKEN": reader, "PI_BIN": pi},
            cwd=root, text=True, capture_output=True, timeout=25,
        )
        case.assertEqual(run.returncode, 0, run.stderr)
        self.assertEqual(len(requests), 2)
        self.assertIn("FIRST_VALUE", json.dumps(requests[0]))
        encoded_second = json.dumps(requests[1])
        self.assertNotIn("FIRST_VALUE", encoded_second)
        self.assertEqual(encoded_second.count("SECOND_VALUE"), 1)
        managed = [json.dumps(message) for message in requests[1]
                   if "QuoteMem-team room data." in json.dumps(message)]
        self.assertEqual(len(managed), 1)
        self.assertIn("pending_publication", managed[0])
        self.assertIn("PENDING_VALUE", managed[0])
        recipient = WorkspaceClient(team, "demo", writer)
        before = recipient.post("contexts", {"query": "migration"})
        self.assertNotIn("PENDING_VALUE", json.dumps(before))
        with store.transaction() as db:
            pending = db.execute("SELECT v.id,v.state FROM publication_versions v "
                                 "JOIN publications p ON p.id=v.publication_id "
                                 "WHERE p.key='handoff'").fetchone()
        self.assertEqual(pending["state"], "proposed")
        call_mcp(reader, "memory_confirm", {"version_id": pending["id"], "operation_id": "manual-probe"})
        after = recipient.post(f"contexts/{before['context_id']}/refresh", {"generation": before["generation"]})
        self.assertIn("PENDING_VALUE", json.dumps(after["upsert"]))

    def start(self, handler_class):
        server = ThreadingHTTPServer(("127.0.0.1", 0), handler_class)
        thread = threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return f"http://127.0.0.1:{server.server_port}"
