"""One DFX Room across a real Codex CLI, Pi, and DeepSeek Harness."""

import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from urllib.parse import urlsplit

from test_dsh_live import ScriptedDshModel
from test_intake import LOG, NOTE, ROOT, ROLL, ROLL2, RoomIntakeFixture


REPO = Path(__file__).resolve().parents[1]


class HarnessModel(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_POST(self):
        payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.observations.append(time.monotonic_ns())
        self.server.requests.append(payload)
        if self.path.endswith("/responses"):
            self.stream_responses(payload)
        elif self.path.endswith("/chat/completions"):
            self.completions(payload)
        else:
            self.send_error(404)

    def sse(self, events):
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        for event in events:
            self.wfile.write(f"data: {json.dumps(event)}\n\n".encode())
        self.wfile.write(b"data: [DONE]\n\n")

    def stream_responses(self, payload):
        qualified = [(root["name"], tool["name"]) for root in payload.get("tools", [])
                     if root.get("type") == "namespace" for tool in root.get("tools", [])]
        unqualified = [(None, tool["name"]) for tool in payload.get("tools", [])
                       if tool.get("type") == "function"]
        namespace, tool = next(((space, name) for space, name in qualified + unqualified
                                if name.endswith(self.server.response_tool)), (None, None))
        completed = any(item.get("type") in {"function_call_output", "mcp_call"}
                        for item in payload.get("input", []) if isinstance(item, dict))
        output_id = f"resp_dfx_{len(self.server.requests)}"
        envelope = {"id": output_id, "object": "response", "model": payload.get("model", "fixture"),
                    "created_at": 0, "status": "in_progress", "output": []}
        events = [{"type": "response.created", "response": envelope}]
        if tool and not completed and len(self.server.requests) == 1:
            args = json.dumps(self.server.arguments)
            item = {"type": "function_call", "id": "fc_dfx", "call_id": "call_dfx",
                    "name": tool, "arguments": args, "status": "completed"}
            if namespace:
                item["namespace"] = namespace
            events.extend([
                {"type": "response.output_item.added", "output_index": 0,
                 "item": {**item, "arguments": "", "status": "in_progress"}},
                {"type": "response.function_call_arguments.delta", "output_index": 0,
                 "item_id": item["id"], "delta": args},
                {"type": "response.function_call_arguments.done", "output_index": 0,
                 "item_id": item["id"], "arguments": args},
            ])
        else:
            segment = {"type": "output_text", "text": "Fixture finished.", "annotations": []}
            item = {"type": "message", "id": "msg_dfx", "role": "assistant", "status": "completed",
                    "content": [segment]}
            events.extend([
                {"type": "response.output_item.added", "output_index": 0,
                 "item": {**item, "status": "in_progress", "content": []}},
                {"type": "response.content_part.added", "item_id": item["id"], "output_index": 0,
                 "content_index": 0, "part": {**segment, "text": ""}},
                {"type": "response.output_text.delta", "item_id": item["id"], "output_index": 0,
                 "content_index": 0, "delta": segment["text"]},
            ])
        events.extend([
            {"type": "response.output_item.done", "output_index": 0, "item": item},
            {"type": "response.completed", "response": {**envelope, "status": "completed",
             "output": [item], "usage": {"input_tokens": 10, "output_tokens": 8, "total_tokens": 18}}},
        ])
        self.sse(events)

    def completions(self, payload):
        if (self.server.arguments is not None and len(self.server.requests) == 1
                and any(t.get("function", {}).get("name") == "memory_room_intake"
                        for t in payload.get("tools", []))):
            delta = {"role": "assistant", "tool_calls": [{"index": 0, "id": "call_intake", "type": "function",
                      "function": {"name": "memory_room_intake", "arguments": json.dumps(self.server.arguments)}}]}
            finish = "tool_calls"
        else:
            delta = {"role": "assistant", "content": "Fixture finished."}
            finish = "stop"
        self.sse([{"id": "dfx", "object": "chat.completion.chunk", "created": 0, "model": "fixture",
                   "choices": [{"index": 0, "delta": output, "finish_reason": reason}]}
                  for output, reason in ((delta, None), ({}, finish))])


@unittest.skipUnless(os.environ.get("CODEX_BIN") and os.environ.get("PI_BIN")
                     and (os.environ.get("DSH_BIN") or os.environ.get("TEAM_DFX_DSH_SSH_HOST")),
                     "Set CODEX_BIN, PI_BIN and DSH_BIN or TEAM_DFX_DSH_SSH_HOST for the DFX fixture")
class ThreeHarnessDFXTest(RoomIntakeFixture, unittest.TestCase):
    def sharing_classifier(self):
        if os.environ.get("TEAM_DFX_REAL_CLASSIFIER") != "1":
            return super().sharing_classifier()
        from quotemem_team.sharing_model import SharingModel

        model = SharingModel.from_environment()
        self.assertIsNotNone(model, "Set the TEAM_SHARING_MODEL settings for real DFX classification")

        def classify(payload):
            self.model_calls.append(payload)
            return model(payload)

        return classify

    def local_server(self, factory):
        server = self.start_server(factory)
        server.requests = []
        server.observations = []
        return server, f"http://127.0.0.1:{server.server_port}"

    def run_host(self, path, args, folder, extra):
        env = {"PATH": os.environ["PATH"], "NO_PROXY": "127.0.0.1,localhost",
               "PYTHONPATH": os.environ.get("PYTHONPATH", str(REPO)),
               "TEAM_URL": self.url, "TEAM_WORKSPACE": "project", "TEAM_ROOM_ID": "dfx", **extra}
        if os.environ.get("CADDY_BIN"):
            env.update(TEAM_URL=self.proxy_url, TEAM_CA_FILE=str(self.ca_file),
                       NODE_EXTRA_CA_CERTS=str(self.ca_file))
        outcome = subprocess.run([path, *args], cwd=folder, env=env, capture_output=True, text=True, timeout=65)
        return self.checked_host_output(outcome, extra["TEAM_TOKEN"])

    def checked_host_output(self, outcome, token):
        self.assertEqual(outcome.returncode, 0,
                         (outcome.stderr + outcome.stdout).replace(token, "[redacted]")[-4000:])
        return outcome.stdout

    def test_one_dfx_room_across_codex_pi_and_dsh(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        dsh_host = os.environ.get("TEAM_DFX_DSH_SSH_HOST")
        if dsh_host:
            self.assertTrue(os.environ.get("CADDY_BIN"), "Set CADDY_BIN to test DSH over SSH and HTTPS")
        if os.environ.get("CADDY_BIN"):
            from test_caddy_live import caddy_endpoint

            self.proxy_url, self.ca_file = self.enterContext(caddy_endpoint(folder, urlsplit(self.url).port))
        source = self.evidence(ROOT, "room:dfx")
        early_rollout = self.evidence(ROLL, "room:dfx")
        raw = self.evidence(LOG, "private")
        self.suggest = [self.draft(ROOT, "root_cause", source), self.draft(ROLL, "rollout", early_rollout),
                        self.draft(LOG, "raw_log", raw), self.draft(NOTE, "note", action="private")]
        codex, codex_provider = self.local_server(HarnessModel)
        codex.response_tool = "memory_room_intake"
        record = {"record": "\n".join((ROOT, ROLL, LOG, NOTE)), "evidence_ids": [source, early_rollout, raw]}
        codex.arguments = {"room_id": "dfx", "operation_id": "dfx-codex", **record}
        conf = folder / "codex"
        conf.mkdir(mode=0o700)
        (conf / "config.toml").write_text(f"""
model_provider = "dfx_fixture"
model = "gpt-5.4"
[model_providers.dfx_fixture]
name = "DFX fixture"
base_url = "{codex_provider}/v1"
wire_api = "responses"
requires_openai_auth = false
[features]
tool_search = false
[mcp_servers.team]
command = {json.dumps(sys.executable)}
args = ["-m", "quotemem_team.mcp"]
env_vars = ["TEAM_URL", "TEAM_WORKSPACE", "TEAM_TOKEN", "TEAM_CA_FILE", "PYTHONPATH"]
[mcp_servers.team.tools.memory_room_intake]
approval_mode = "approve"
[mcp_servers.team.tools.context_build]
approval_mode = "approve"
[mcp_servers.team.tools.context_refresh]
approval_mode = "approve"
""")
        def run_codex(prompt):
            return self.run_host(os.environ["CODEX_BIN"],
                                 ["exec", "--skip-git-repo-check", "--ephemeral", "--json", prompt],
                                 folder, {"CODEX_HOME": str(conf), "TEAM_TOKEN": self.codex.token})

        codex_output = run_codex("Submit the isolated DFX record.")
        self.assertTrue(any(item.get("type") == "function_call_output"
                            for request in codex.requests for item in request.get("input", [])),
                        (codex_output, [(row.get("type"), row.get("name"))
                                        for row in codex.requests[0].get("tools", [])]))
        self.assertEqual(len(self.model_calls), 1, codex_output)
        first = self.codex.post("rooms/dfx/intake", record, operation_id="dfx-codex")
        candidates = first["candidates"]
        self.assertEqual(len(candidates), 4, candidates)
        self.assertEqual({item["text"]: item["state"] for item in candidates},
                         {ROOT: "shared", ROLL: "pending", LOG: "private", NOTE: "private"}, candidates)
        root = next(item for item in candidates if item["text"] == ROOT)
        self.assertEqual(root["credential"], "codex")
        root_revision = root["revision_id"]

        update = self.lead.post("rooms/dfx/position/propose", {
            "expected_version": 1, "profile": {"categories": ["root_cause", "rollout"]}, "reason": "Rollout is in scope",
        })
        self.lead.post("rooms/dfx/position/decide", {"version": update["version"], "approve": True})
        self.human.post("rooms/dfx/member-position/update", {"expected_version": 2,
            "profile": {"grants": {"root_cause": "room", "rollout": "room"}, "private_categories": ["raw_log"]},
            "reason": "Future rollout checks can be shared",
        })
        latest = self.evidence(ROLL2, "room:dfx")
        self.suggest = [self.draft(ROLL2, "rollout", latest)]
        pi, pi_provider = self.local_server(HarnessModel)
        new_record = {"record": ROLL2, "evidence_ids": [latest]}
        pi.arguments = {"operation_id": "dfx-pi", **new_record}
        config = folder / "pi"
        config.mkdir()
        (config / "models.json").write_text(json.dumps({"providers": {"local": {
            "baseUrl": f"{pi_provider}/v1", "api": "openai-completions", "apiKey": "fixture",
            "models": [{"id": "fixture"}],
        }}}))
        extension = REPO / "adapters/pi/extension.mjs"
        def run_pi(prompt):
            return self.run_host(os.environ["PI_BIN"], ["--no-extensions", "--no-session", "--no-mcp", "--provider",
                                 "local", "--model", "fixture", "-e", str(extension), "-p", prompt],
                                 folder, {"PI_CODING_AGENT_DIR": str(config), "TEAM_TOKEN": self.pi.token})

        run_pi("Submit this DFX rollout verification.")
        self.assertEqual(len(self.model_calls), 2)
        second = self.pi.post("rooms/dfx/intake", new_record, operation_id="dfx-pi")["candidates"][0]
        self.assertEqual((second["state"], second["credential"], second["room_version"], second["member_version"]),
                         ("shared", "pi", 2, 3))
        self.assertTrue(any(message.get("role") == "tool" for request in pi.requests for message in request["messages"]))

        dsh, provider = self.local_server(ScriptedDshModel)
        dsh.plan = ()
        def main_request(payload):
            return any(tool["name"] == "memory_room_intake" for tool in payload.get("tools", []))

        def dsh_answer(payload):
            if main_request(payload):
                dsh.observations.append(time.monotonic_ns())
            return "DFX checked."

        dsh.answer = dsh_answer
        dsh_env = {"DSH_HOME": str(folder / "dsh"), "DSH_AGENTS_HOME": str(folder / "dsh-agent"),
                   "DSH_TELEMETRY_DISABLED": "1", "DEEPSEEK_API_KEY": "fixture-key", "DEEPSEEK_BASE_URL": provider,
                   "TEAM_TOKEN": self.dsh.token}
        bundle = str(REPO / "quotemem_team/dsh_native")
        remote = None
        if dsh_host:
            from remote_dsh import remote_dsh

            remote = self.enterContext(remote_dsh(
                dsh_host, os.environ.get("TEAM_DFX_REMOTE_DSH_BIN", "dsh"), bundle=Path(bundle), ca_file=self.ca_file,
                service_port=urlsplit(self.proxy_url).port, model_port=dsh.server_port,
                ssh_config=os.environ.get("TEAM_DFX_SSH_CONFIG"),
            ))

        def run_dsh(*arguments):
            if remote is not None:
                args = [remote.root + "/bundle" if arg == bundle else arg for arg in arguments]
                result = remote.run(args, workspace="project", room="dfx", token=self.dsh.token)
                return self.checked_host_output(result, self.dsh.token)
            return self.run_host(os.environ["DSH_BIN"], arguments, folder, dsh_env)

        run_dsh("plugin", "--profile", "headless", "add", "--offline", bundle)
        prompt = "DFX 连接池与灰度验证"
        events = [json.loads(line) for line in run_dsh("--profile", "headless", "--json", prompt).splitlines()]
        before = json.dumps(next(payload for payload in dsh.requests if main_request(payload))["messages"],
                            ensure_ascii=False)
        self.assertIn(ROOT, before)
        self.assertIn(ROLL2, before)
        self.assertNotIn(ROLL, before)
        self.assertNotIn(LOG, before)
        self.assertNotIn(NOTE, before)
        main = events[0]["sessionId"]
        pi.arguments = None
        pi.requests.clear()
        run_pi(prompt)
        self.assertIn(ROOT, json.dumps(pi.requests[0]["messages"], ensure_ascii=False))

        codex.response_tool = "context_build"
        codex.arguments = {"query": prompt, "room_id": "dfx", "shared_only": True}
        codex.requests.clear()
        items = [json.loads(line).get("item", {}) for line in run_codex(prompt).splitlines()]
        built = next(item for item in items if item.get("tool") == "context_build" and item["status"] == "completed")
        view = built["result"]["structured_content"]
        self.assertIn(root_revision, [row["revision_id"] for row in view["items"]])

        codex.response_tool = "context_refresh"
        codex.arguments = {key: view[key] for key in ("context_id", "generation")}
        for model in (codex, pi, dsh):
            model.requests.clear()
            model.observations.clear()
        self.codex.post(f"evidence/{source}/withdraw", {})
        withdrawn_at = time.monotonic_ns()
        with ThreadPoolExecutor(max_workers=3) as workers:
            calls = (workers.submit(run_dsh, "--profile", "headless", "--json", "--session-id", main, prompt),
                     workers.submit(run_pi, prompt), workers.submit(run_codex, "Refresh the exact DFX context."))
            _, _, codex_output = (call.result() for call in calls)
        current = json.dumps(next(payload for payload in dsh.requests if main_request(payload))["messages"],
                             ensure_ascii=False)
        self.assertNotIn(ROOT, current)
        self.assertIn(ROLL2, current)
        pi_messages = json.dumps(pi.requests[0]["messages"], ensure_ascii=False)
        self.assertNotIn(ROOT, pi_messages)
        self.assertIn(ROLL2, pi_messages)
        items = [json.loads(line).get("item", {}) for line in codex_output.splitlines()]
        refreshed = next(item for item in items if item.get("tool") == "context_refresh" and item["status"] == "completed")
        result = refreshed["result"]["structured_content"]
        self.assertIn(root_revision, result["remove"])
        self.assertIn(second["revision_id"], result["order"])
        timings = [(name, (model.observations[index] - withdrawn_at) / 1e6)
                   for name, model, index in (("DSH", dsh, 0), ("Pi", pi, 0), ("Codex", codex, 1))]
        print("DFX withdrawal acknowledgement to next provider observation (ms)", timings, flush=True)
