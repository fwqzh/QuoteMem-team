"""Exercise the documented TLS proxy against the actual Caddy executable."""

import json
import os
from pathlib import Path
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from http.server import ThreadingHTTPServer
from urllib.error import URLError
from urllib.request import urlopen

from quotemem_team import rooms
from quotemem_team.__main__ import handler
from quotemem_team.mcp import Bridge
from quotemem_team.store import Store, encode


ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(os.environ.get("CADDY_BIN"), "set CADDY_BIN to test the HTTPS deployment")
class HTTPSDeploymentTest(unittest.TestCase):
    def test_caddy_proxies_independent_members_with_verified_tls(self):
        with tempfile.TemporaryDirectory() as directory:
            local = Path(directory)
            store = Store(local / "workspace.sqlite3")
            alice = store.member("review", "alice", "member")
            bob = store.member("review", "bob", "member")
            with store.transaction(write=True) as db:
                actor = store.authenticate(db, "review", f"Bearer {alice}")
                room = rooms.list_rooms(db, actor)["items"][0]["room_id"]
                rooms.set_room_member(db, actor, room, "bob", "member")
            with ThreadingHTTPServer(("127.0.0.1", 0), handler(store)) as backend:
                worker = threading.Thread(target=backend.serve_forever, daemon=True)
                worker.start()
                try:
                    self.run_through_proxy(local, backend.server_port, alice, bob)
                finally:
                    backend.shutdown()
                    worker.join()

    def run_through_proxy(self, local, backend_port, alice, bob):
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            proxy_port = listener.getsockname()[1]
        url = f"https://127.0.0.1:{proxy_port}"
        config = local / "Caddyfile"
        config.write_text(
            "{\n\tadmin off\n\tauto_https disable_redirects\n"
            "\tskip_install_trust\n\tdefault_bind 127.0.0.1\n}\n"
            + (ROOT / "deploy/Caddyfile").read_text()
        )
        env = {**os.environ, "XDG_CONFIG_HOME": str(local / "config"),
               "XDG_DATA_HOME": str(local / "data"), "TEAM_SITE": url,
               "TEAM_PORT": str(backend_port)}
        ca_file = local / "data/caddy/pki/authorities/local/root.crt"
        log = local / "caddy.log"
        with log.open("w") as output:
            proxy = subprocess.Popen(
                [os.environ["CADDY_BIN"], "run", "--config", str(config), "--adapter", "caddyfile"],
                stdout=output, stderr=output, env=env,
            )
            try:
                self.exercise_proxy(proxy, log, url, ca_file, local / "workspace.sqlite3", alice, bob)
            finally:
                if proxy.poll() is None:
                    proxy.terminate()
                try:
                    proxy.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proxy.kill()
                    proxy.wait()

    def exercise_proxy(self, proxy, log, url, ca_file, db, alice, bob):
        deadline = time.monotonic() + 10
        while proxy.poll() is None and time.monotonic() < deadline:
            if ca_file.exists():
                try:
                    tls = ssl.create_default_context(cafile=ca_file)
                    with urlopen(url + "/health", context=tls, timeout=0.5) as response:
                        self.assertEqual(json.load(response), {"status": "ok"})
                        break
                except (URLError, OSError):
                    pass
            time.sleep(0.05)
        else:
            self.fail(log.read_text())

        def tool(client, name, **arguments):
            return client.call({"name": name, "arguments": arguments})["structuredContent"]

        self.assertEqual(tool(Bridge(url, "review", bob), "context_build", query="review"),
                         {"error": "service_unavailable"})
        writer = Bridge(url, "review", alice, ca_file)
        proof = tool(writer, "evidence_register", quote="private review", source="log:private")
        tool(writer, "memory_publish", key="private", assertion="private review",
             evidence_id=proof["evidence_id"])
        room = writer.post("rooms/list", {})["items"][0]["room_id"]
        publication = writer.post("publications", {"room_id": room, "key": "team",
                                                    "assertion": "team review", "source": "log:team"})
        writer.post(f"publications/versions/{publication['version_id']}/confirm", {})

        requests = [
            {"id": 1, "method": "initialize", "params": {"protocolVersion": "2025-11-25"}},
            {"method": "notifications/initialized"},
            {"id": 2, "method": "tools/call",
             "params": {"name": "context_build", "arguments": {"query": "review"}}},
        ]
        result = subprocess.run(
            [sys.executable, "-m", "quotemem_team.mcp"],
            input="".join(encode({"jsonrpc": "2.0", **request}) + "\n" for request in requests),
            cwd=ROOT, env={**os.environ, "TEAM_URL": url, "TEAM_CA_FILE": str(ca_file),
                           "TEAM_WORKSPACE": "review", "TEAM_TOKEN": bob},
            capture_output=True, text=True, check=True, timeout=5,
        )
        view = json.loads(result.stdout.splitlines()[1])["result"]["structuredContent"]
        self.assertEqual([item["assertion"] for item in view["items"]], ["team review"])

        revoked = subprocess.run(
            [sys.executable, "-m", "quotemem_team", "--db", str(db), "revoke-member", "review", "bob"],
            cwd=ROOT, capture_output=True, text=True, check=True, timeout=5,
        )
        self.assertEqual(json.loads(revoked.stdout), {"revoked": True})
        reader = Bridge(url, "review", bob, ca_file)
        self.assertEqual(tool(reader, "context_refresh", context_id=view["context_id"],
                              generation=view["generation"]), {"error": "unauthorized"})
