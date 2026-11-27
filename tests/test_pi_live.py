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
SHARE_PROMPT = "Share a migration handoff observation."
READ_PROMPT = "What is the migration handoff?"


def expect_terminal(master, output, marker, offset=0):
    deadline = time.monotonic() + 15
    while marker not in output[offset:]:
        timeout = max(0, deadline - time.monotonic())
        if not select.select([master], [], [], timeout)[0]:
            raise AssertionError(f"Missing terminal output {marker!r}")
        chunk = os.read(master, 4096)
        if not chunk:
            raise AssertionError(f"Terminal closed while waiting for {marker!r}")
        output.extend(chunk)


class PiTerminal:
    def __init__(self, stack, root, model, endpoint, credential, first_prompt):
        import termios

        self.profile = root / "agent"
        self.profile.mkdir(parents=True)
        self.model_config = self.profile / "models.json"
        self.model_config.write_text(json.dumps({"providers": {"local": {
            "baseUrl": f"{model}/v1", "api": "openai-completions", "apiKey": "fixture",
            "models": [{"id": "fixture"}],
        }}}))
        self.original_model = self.model_config.read_bytes()
        self.output = bytearray()
        self.master, slave = os.openpty()
        stack.callback(os.close, self.master)
        env = {"HOME": str(root), "PATH": os.environ["PATH"], "TERM": "xterm-256color",
               "PI_OFFLINE": "1", "PI_BIN": os.environ["PI_BIN"], "PI_CODING_AGENT_DIR": str(self.profile)}
        try:
            termios.tcsetwinsize(slave, (32, 150))
            self.process = subprocess.Popen(
                [LAUNCHER, "--no-extensions", "--no-session", "--no-mcp", "--provider", "local",
                 "--model", "fixture", "--no-tools", "--tools", "memory_share", first_prompt],
                env=env, cwd=root, stdin=slave, stdout=slave, stderr=slave,
            )
        finally:
            os.close(slave)
        stack.callback(self.close)
        for prompt, value in ((b"Workspace URL", endpoint), (b"Workspace name", "demo"),
                              (b"Device credential", credential)):
            self.expect(prompt)
            os.write(self.master, value.encode() + b"\n")

    def expect(self, marker, offset=0):
        expect_terminal(self.master, self.output, marker, offset)

    def send(self, line):
        offset = len(self.output)
        os.write(self.master, line.encode() + b"\r")
        return offset

    def close(self):
        self.process.terminate()
        try:
            self.process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait(timeout=5)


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
                    expect_terminal(master, transcript, b"Device credential ")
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


@unittest.skipUnless(os.name == "posix" and os.environ.get("PI_BIN"),
                     "set PI_BIN to run against a real Pi executable in a POSIX terminal")
class LivePiTest(unittest.TestCase):
    def test_two_pi_terminals_share_confirm_and_refresh(self):
        stack = self.enterContext(ExitStack())
        root = Path(stack.enter_context(tempfile.TemporaryDirectory())).resolve()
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
                    delta = {"role": "assistant", "content": f"Fixture response {len(requests)}"}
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
        publisher = PiTerminal(stack, root / "publisher", provider, team, reader, SHARE_PROMPT)
        publisher.expect(b"Fixture response 2")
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
        with store.transaction() as db:
            pending = db.execute("SELECT v.id,v.state FROM publication_versions v "
                                 "JOIN publications p ON p.id=v.publication_id "
                                 "WHERE p.key='handoff'").fetchone()
        self.assertEqual(pending["state"], "proposed")
        version_id = pending["id"]
        confirm_command = f"/team-confirm {version_id}"
        publisher.expect(confirm_command.encode())

        recipient = PiTerminal(stack, root / "recipient", provider, team, writer, READ_PROMPT)
        recipient.expect(b"Fixture response 3")
        self.assertNotIn("PENDING_VALUE", json.dumps(requests[2]))

        publisher.expect(b"Publication confirmed.", publisher.send(confirm_command))
        self.assertEqual(len(requests), 3, "confirmation must be handled as a terminal command")
        recipient.expect(b"Fixture response 4", recipient.send(READ_PROMPT))
        self.assertIn("PENDING_VALUE", json.dumps(requests[3]))
        self.assertIn(version_id, json.dumps(requests[3]))

        client = WorkspaceClient(team, "demo", reader)
        client.post(f"publications/{version_id}/withdraw", {})
        recipient.expect(b"Fixture response 5", recipient.send(READ_PROMPT))
        self.assertNotIn("PENDING_VALUE", json.dumps(requests[4]))
        self.assertIn("SECOND_VALUE", json.dumps(requests[4]))
        self.assertEqual(len(requests), 5)

        for terminal, credential in ((publisher, reader), (recipient, writer)):
            self.assertNotIn(credential.encode(), terminal.output)
            self.assertEqual(terminal.model_config.read_bytes(), terminal.original_model)
            for config in terminal.profile.glob("*.json"):
                self.assertNotIn(credential.encode(), config.read_bytes())

    def start(self, handler_class):
        server = ThreadingHTTPServer(("127.0.0.1", 0), handler_class)
        thread = threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return f"http://127.0.0.1:{server.server_port}"
