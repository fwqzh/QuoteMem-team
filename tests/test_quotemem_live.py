"""Opt-in contract test against a real QuoteMem service and local test providers."""

import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from quotemem_team import receipts
from quotemem_team.quotemem import read_quote
from quotemem_team.store import Store

QUOTE = "I live in Lisbon."


def source_id(value):
    if isinstance(value, dict):
        if value.get("text") == QUOTE and isinstance(value.get("source_id"), str):
            return value["source_id"]
        return next((item for child in value.values() if (item := source_id(child))), None)
    if isinstance(value, list):
        return next((item for child in value if (item := source_id(child))), None)
    if isinstance(value, str):
        try:
            decoded = json.loads(value)
        except ValueError:
            return None
        if isinstance(decoded, (dict, list)):
            return source_id(decoded)
    return None


class SyntheticProvider(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        model = request.get("model", "fixture")
        if self.path.endswith("/embeddings"):
            inputs = request["input"]
            count = len(inputs) if isinstance(inputs, list) else 1
            data = {"object": "list", "model": model, "data": [
                {"object": "embedding", "index": index, "embedding": [1.0] + [0.0] * 1023}
                for index in range(count)
            ]}
        else:
            fixture_id = source_id(request.get("messages", []))
            facts = []
            if fixture_id:
                facts.append({
                    "support_groups": [{"quotes": [{"source_id": fixture_id, "quote": QUOTE}]}],
                    "anchors": ["user"], "statement": "The user lives in Lisbon.", "kind": "state",
                    "time": {"kind": "none", "text": None}, "naming": [], "revises": [],
                    "corrects_text": None, "keywords": ["Lisbon"], "sensitivity": [],
                })
            data = {"id": "fixture", "object": "chat.completion", "created": 0, "model": model,
                    "choices": [{"index": 0, "finish_reason": "stop", "message": {
                        "role": "assistant", "content": json.dumps({
                            "new_entities": [], "unresolved_referents": [], "facts": facts,
                        }),
                    }}]}
        content = json.dumps(data).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(content)))
        self.end_headers()
        self.wfile.write(content)


@unittest.skipUnless(os.environ.get("QUOTEMEM_LIVE_BIN"), "set QUOTEMEM_LIVE_BIN to run live QuoteMem")
class LiveQuoteMemTest(unittest.TestCase):
    def test_add_list_provenance_against_real_service(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        provider = ThreadingHTTPServer(("127.0.0.1", 0), SyntheticProvider)
        thread = threading.Thread(target=provider.serve_forever, args=(0.01,), daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(provider.server_close)
        self.addCleanup(provider.shutdown)

        with socket.socket() as candidate:
            candidate.bind(("127.0.0.1", 0))
            port = candidate.getsockname()[1]
        url = f"http://127.0.0.1:{port}"
        fake = f"http://127.0.0.1:{provider.server_port}/v1"
        env = {key: value for key, value in os.environ.items()
               if not key.startswith(("QUOTEMEM_", "DASHSCOPE_"))}
        env.update({
            "NO_PROXY": "127.0.0.1,localhost",
            "no_proxy": "127.0.0.1,localhost",
            "QUOTEMEM_TOKEN": "local-fixture-token",
            "QUOTEMEM_CHAT_BASE_URL": fake,
            "QUOTEMEM_CHAT_MODEL": "fixture-chat",
            "QUOTEMEM_CHAT_REASONING": "off",
            "QUOTEMEM_CHAT_API_KEY": "local-fixture-key",
            "QUOTEMEM_CHAT_STRUCTURED_OUTPUT": "json_object",
            "QUOTEMEM_EMBED_BASE_URL": fake,
            "QUOTEMEM_EMBED_MODEL": "fixture-embed",
            "QUOTEMEM_EMBED_API_KEY": "local-fixture-key",
        })
        output = (root / "upstream.log").open("w+")
        self.addCleanup(output.close)
        service = subprocess.Popen(
            [os.environ["QUOTEMEM_LIVE_BIN"], "serve", "--data-dir", str(root / "data"),
             "--port", str(port), "--review", "fast"],
            env=env, stdout=output, stderr=subprocess.STDOUT,
        )

        def stop():
            if service.poll() is None:
                service.terminate()
                try:
                    service.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    service.kill()
                    service.wait(timeout=5)

        self.addCleanup(stop)
        deadline = time.monotonic() + 30
        while True:
            try:
                with urlopen(url + "/health", timeout=0.5) as response:
                    if response.status == 200:
                        break
            except (HTTPError, URLError, TimeoutError):
                pass
            if time.monotonic() > deadline or service.poll() is not None:
                output.seek(0)
                logs = [line for line in output.read().splitlines() if '"/health"' not in line]
                status = ""
                try:
                    with urlopen(url + "/agent/status", timeout=2) as response:
                        status = response.read().decode()
                except (HTTPError, URLError, TimeoutError):
                    pass
                self.fail("QuoteMem did not start: " + status + "\n" + "\n".join(logs)[-3500:])
            time.sleep(0.1)

        def post(path, body):
            request = Request(url + path, json.dumps(body).encode(),
                              {"Authorization": "Bearer local-fixture-token",
                               "Content-Type": "application/json"})
            with urlopen(request, timeout=20) as response:
                return json.load(response)

        post("/memory/add", {
            "user_id": "test-user", "session_id": "test-session", "request_id": "test-add",
            "messages": [{"role": "user", "content": QUOTE}],
        })
        listed = post("/memory/list", {"user_id": "test-user"})["memories"]
        self.assertTrue(listed)
        memory = listed[0]["memory_id"]
        provenance = post("/memory/provenance", {
            "schema_version": 2, "user_id": "test-user", "target": {"kind": "memory", "memory_id": memory},
        })["data"]
        revision = provenance["revision_id"]
        from unittest.mock import patch
        with patch.dict(os.environ, {"QUOTEMEM_TOKEN": "local-fixture-token"}):
            evidence = read_quote(url, "test-user", memory, revision, 0)
        self.assertEqual(evidence["quote"], QUOTE)

        team_db = root / "team-authority"
        store = Store(team_db)
        store.member("project", "author", "member")
        reader = {"workspace": "project", "principal": "author", "role": "member"}
        cli = [sys.executable, "-m", "quotemem_team", "--data-dir", str(team_db)]
        importer_env = {**env, "QUOTEMEM_TOKEN": "local-fixture-token"}
        imported = subprocess.run(
            cli + ["import-quote", "project", "author", "test-user", memory, revision,
                   "--url", url, "--evidence-mode", "quote"],
            env=importer_env, capture_output=True, text=True, check=True, timeout=10,
        )
        evidence_ref = json.loads(imported.stdout)["evidence_id"]
        with store.transaction(write=True) as db:
            imported_evidence = store.read_evidence(db, reader, evidence_ref)
            self.assertEqual(imported_evidence["provenance"], {
                "kind": "quotemem", "memory_id": memory, "revision_id": revision, "quote_index": 0,
            })
            store.publish(db, reader, {"key": "city", "assertion": "Lives in Lisbon",
                                      "evidence_id": evidence_ref})
            original = store.build(db, reader, {"query": "Lisbon"})
        self.assertEqual(len(original["items"]), 1)

        prepared = post("/memory/forget/prepare", {
            "schema_version": 1, "user_id": "test-user", "client_session_id": "test-session",
            "request_id": "fixture-forget", "memory_id": memory, "expected_revision_id": revision,
        })
        self.assertEqual(prepared["status"], "confirmation_required")
        forgotten = post("/memory/forget/confirm", prepared["confirmation"])
        self.assertEqual(forgotten["status"], "verified")
        reconciliation = subprocess.run(
            cli + ["reconcile-quotes", "project", "--url", url], env=importer_env,
            capture_output=True, text=True, check=True, timeout=10,
        )
        self.assertEqual(json.loads(reconciliation.stdout),
                         {"checked": 1, "withdrawn": 1, "unavailable": 0})
        with store.transaction(write=True) as db:
            refreshed = store.check(db, reader, original["context_id"], {"generation": 1}, refresh=True)
        self.assertEqual(refreshed["remove"], [original["items"][0]["revision_id"]])
        self.assertEqual(refreshed["order"], [])

        post("/memory/add", {
            "user_id": "queued-user", "session_id": "queue-test", "request_id": "queued-add",
            "messages": [{"role": "user", "content": QUOTE}],
        })
        queued_memory = post("/memory/list", {"user_id": "queued-user"})["memories"][0]["memory_id"]
        queued_rev = post("/memory/provenance", {
            "schema_version": 2, "user_id": "queued-user",
            "target": {"kind": "memory", "memory_id": queued_memory},
        })["data"]["revision_id"]
        imported = subprocess.run(
            cli + ["import-quote", "project", "author", "queued-user", queued_memory, queued_rev,
                   "--url", url], env=importer_env, capture_output=True, text=True, check=True, timeout=10,
        )
        queue_ref = json.loads(imported.stdout)["evidence_id"]
        enqueued = subprocess.run(
            cli + ["enqueue-quote-withdrawal", queue_ref, "--forget-entire-upstream-memory"],
            capture_output=True, text=True, check=True, timeout=10,
        )
        queue_receipt = json.loads(enqueued.stdout)["receipt_id"]
        with store.transaction() as db:
            withdrawn = db.execute("SELECT withdrawn FROM evidence WHERE id=?", (queue_ref,)).fetchone()
        self.assertEqual(withdrawn[0], 1)
        failed = subprocess.run(
            cli + ["run-quote-withdrawals", "--url", url], env={**env, "QUOTEMEM_TOKEN": ""},
            capture_output=True, text=True, timeout=10,
        )
        self.assertEqual(failed.returncode, 1)
        self.assertEqual(json.loads(failed.stdout)["outstanding"], 1)
        with store.transaction() as db:
            self.assertEqual(receipts.read(db, queue_receipt)["stage"], "upstream_needs_review")
        subprocess.run(cli + ["receipt", "retry-upstream", queue_receipt], env=importer_env, capture_output=True,
                       text=True, check=True, timeout=10)
        crash_script = """
import os
import sys
from quotemem_team import quotemem
from quotemem_team.store import Store

original = quotemem.forget_job

def crash_after_forgetting(job):
    original(job)
    os._exit(86)

quotemem.forget_job = crash_after_forgetting
quotemem.run_withdrawals(Store(sys.argv[1]), sys.argv[2])
"""
        crashed = subprocess.run(
            [sys.executable, "-c", crash_script, str(team_db), url],
            env=importer_env, capture_output=True, text=True, timeout=20,
        )
        self.assertEqual(crashed.returncode, 86, crashed.stderr)
        self.assertEqual(post("/memory/list", {"user_id": "queued-user"})["memories"], [])
        leased = subprocess.run(
            cli + ["run-quote-withdrawals", "--url", url], env=importer_env,
            capture_output=True, text=True, timeout=10,
        )
        self.assertEqual(leased.returncode, 1)
        self.assertEqual(json.loads(leased.stdout), {"done": 0, "pending": 0, "outstanding": 1})
        with store.transaction(write=True) as db:
            # Advance the persisted deadline without a 90-second wall-clock wait.
            updated = db.execute("UPDATE quote_withdrawals SET lease_until=0 WHERE state='running'")
            self.assertEqual(updated.rowcount, 1)
        retried = subprocess.run(
            cli + ["run-quote-withdrawals", "--url", url], env=importer_env,
            capture_output=True, text=True, check=True, timeout=10,
        )
        self.assertEqual(json.loads(retried.stdout), {"done": 1, "pending": 0, "outstanding": 0})
        self.assertEqual(post("/memory/list", {"user_id": "queued-user"})["memories"], [])
        with store.transaction() as db:
            self.assertEqual([segment["stage"] for segment in receipts.read(db, queue_receipt)["segments"]],
                             ["local_retracted", "upstream_pending", "upstream_needs_review",
                              "upstream_pending", "upstream_unavailable"])

        post("/memory/add", {
            "user_id": "confirm-user", "session_id": "queue-test", "request_id": "confirmed-add",
            "messages": [{"role": "user", "content": QUOTE}],
        })
        confirm_memory = post("/memory/list", {"user_id": "confirm-user"})["memories"][0]["memory_id"]
        confirm_rev = post("/memory/provenance", {
            "schema_version": 2, "user_id": "confirm-user",
            "target": {"kind": "memory", "memory_id": confirm_memory},
        })["data"]["revision_id"]
        imported = subprocess.run(
            cli + ["import-quote", "project", "author", "confirm-user", confirm_memory, confirm_rev,
                   "--url", url], env=importer_env, capture_output=True, text=True, check=True, timeout=10,
        )
        enqueued = subprocess.run(
            cli + ["enqueue-quote-withdrawal", json.loads(imported.stdout)["evidence_id"], "--forget-entire-upstream-memory"],
            capture_output=True, text=True, check=True, timeout=10,
        )
        subprocess.run(cli + ["run-quote-withdrawals", "--url", url], env=importer_env, capture_output=True,
                       text=True, check=True, timeout=10)
        with store.transaction() as db:
            self.assertEqual(receipts.read(db, json.loads(enqueued.stdout)["receipt_id"])["stage"], "upstream_confirmed")
        self.assertEqual(post("/memory/list", {"user_id": "confirm-user"})["memories"], [])
