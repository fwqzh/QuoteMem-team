"""Optional live Pi test using only local services and a scripted model."""

import json
import os
import subprocess
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from quotemem_team.__main__ import handler
from quotemem_team.store import Store


@unittest.skipUnless(os.environ.get("PI_BIN"), "set PI_BIN to run against a real Pi executable")
class LivePiTest(unittest.TestCase):
    def test_pi_replaces_context_between_model_requests(self):
        pi = os.environ["PI_BIN"]
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name).resolve()
        config = root / "pi"
        config.mkdir()
        read_file = root / "fixture.txt"
        read_file.write_text("safe local fixture")
        store = Store(root / "team.sqlite3")
        reader = store.member("demo", "reader", "member")
        author = {"workspace": "demo", "role": "member", "principal": "author"}
        with store.transaction(write=True) as db:
            source = store.evidence(db, author, {"scope": "team", "quote": "fixture",
                                                "source": "test"})
            body = {**source, "scope": "team", "key": "migration", "assertion": "migration FIRST_VALUE"}
            first = store.publish(db, author, body)
        requests = []
        case = self

        class Model(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                requests.append(payload["messages"])
                if len(requests) == 1:
                    with store.transaction(write=True) as db:
                        store.publish(db, author, {**body, "assertion": "migration SECOND_VALUE",
                                                  "expected_revision_id": first["revision_id"]})
                    delta = {"role": "assistant", "tool_calls": [{
                        "index": 0, "id": "call_read", "type": "function",
                        "function": {"name": "read", "arguments": json.dumps({"path": str(read_file)})},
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
        provider = self.start(Model)
        (config / "models.json").write_text(json.dumps({"providers": {"local": {
            "baseUrl": f"{provider}/v1", "api": "openai-completions", "apiKey": "fixture",
            "models": [{"id": "fixture"}],
        }}}))
        extension = Path(__file__).resolve().parents[1] / "adapters/pi/extension.mjs"
        run = subprocess.run(
            [pi, "--no-extensions", "--no-session", "--no-mcp", "--provider", "local",
             "--model", "fixture", "-e", str(extension), "-p", "Read the local fixture."],
            env={**os.environ, "PI_CODING_AGENT_DIR": str(config), "TEAM_URL": team,
                 "TEAM_WORKSPACE": "demo", "TEAM_TOKEN": reader, "TEAM_CONTEXT_QUERY": "migration"},
            cwd=root, text=True, capture_output=True, timeout=25,
        )
        case.assertEqual(run.returncode, 0, run.stderr)
        self.assertEqual(len(requests), 2)
        self.assertIn("FIRST_VALUE", json.dumps(requests[0]))
        encoded_second = json.dumps(requests[1])
        self.assertNotIn("FIRST_VALUE", encoded_second)
        self.assertEqual(encoded_second.count("SECOND_VALUE"), 1)

    def start(self, handler_class):
        server = ThreadingHTTPServer(("127.0.0.1", 0), handler_class)
        thread = threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return f"http://127.0.0.1:{server.server_port}"
