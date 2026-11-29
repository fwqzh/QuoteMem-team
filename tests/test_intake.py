"""Exercise the Room intake and policy control plane over the real authority."""

import json
import tempfile
import threading
import unittest
from http.client import RemoteDisconnected
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError

from quotemem_team.__main__ import handler
from quotemem_team.client import WorkspaceClient
from quotemem_team.sharing_model import SharingModel
from quotemem_team.store import Store


ROOT = "DFX 连接池过载导致请求排队"
ROLL = "DFX 灰度验证通过 rollout-one"
ROLL2 = "DFX 灰度验证通过 rollout-two"
LOG = "DFX internal_raw_log 非公开"
NOTE = "DFX personal_note 个人备忘"


class RoomIntakeFixture:
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.store = Store(root / "authority")
        self.addCleanup(self.store.close)
        self.store.member("project", "lead", "admin")
        self.store.member("project", "alice", "member")
        self.store.member("project", "bob", "member")
        self.model_calls = []
        self.suggest = []
        self.before_model_result = None
        self.drop_intake_reply = False
        classifier = self.sharing_classifier()
        fixture = self

        class IntakeHandler(handler(self.store, classifier=classifier)):
            def reply(self, status, body):
                if status == 200 and fixture.drop_intake_reply and self.path.endswith("/dfx/intake"):
                    fixture.drop_intake_reply = False
                    self.close_connection = True
                    return
                super().reply(status, body)

        server = self.start_server(IntakeHandler)
        self.url = f"http://127.0.0.1:{server.server_port}"
        self.lead = self.client("lead", "human", "admin")
        self.human = self.client("alice", "human", "review")
        self.codex = self.client("alice", "agent", "codex")
        self.pi = self.client("alice", "agent", "pi")
        self.dsh = self.client("bob", "agent", "dsh")
        self.lead.post("rooms", {"room_id": "dfx", "position": {
            "purpose": "Verified troubleshooting conclusions", "categories": ["root_cause"],
        }})
        for name in ("alice", "bob"):
            self.lead.post("rooms/dfx/members", {"principal": name, "role": "member"})
        self.human.post("rooms/dfx/member-position/update", {
            "expected_version": 1, "profile": {"grants": {"root_cause": "room"}, "private_categories": ["raw_log"]},
            "reason": "Share diagnosis and keep raw logs private",
        })

    def sharing_classifier(self):
        fixture = self

        class ClassifierFixture(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_POST(self):
                if self.path != "/v1/chat/completions" or self.headers.get("Authorization") != "Bearer test-model-key":
                    self.send_error(404)
                    return
                request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                fixture.model_calls.append(json.loads(request["messages"][1]["content"]))
                if fixture.before_model_result:
                    fixture.before_model_result()
                proposals = json.dumps({"candidates": fixture.suggest})
                result = {"choices": [{"message": {"content": proposals}}]}
                self.send_response(200)
                self.end_headers()
                self.wfile.write(json.dumps(result).encode())

        model = self.start_server(ClassifierFixture)
        return SharingModel(f"http://127.0.0.1:{model.server_port}/v1", "fixture", "test-model-key")

    def start_server(self, factory):
        server = ThreadingHTTPServer(("127.0.0.1", 0), factory)
        thread = threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return server

    def client(self, member, kind, name):
        return WorkspaceClient(self.url, "project", self.store.issue_credential("project", member, kind, name))

    def evidence(self, body, scope):
        return self.human.post("evidence", {"scope": scope, "source": "test:dfx", "quote": body,
                                            "evidence_mode": "quote"})["evidence_id"]

    @staticmethod
    def draft(quote, category, support=None, action="share", audience="room"):
        return {"quote": quote, "category": category, "action": action, "audience": audience,
                "support": support, "reason": "DFX review"}

    def recall(self, query):
        return self.dsh.post("contexts", {"query": query, "room_id": "dfx", "shared_only": True})


class RoomIntakeTest(RoomIntakeFixture, unittest.TestCase):
    def test_retry_after_losing_publication_response(self):
        source = self.evidence(ROOT, "room:dfx")
        self.suggest = [self.draft(ROOT, "root_cause", source)]
        body = {"record": ROOT, "evidence_ids": [source]}
        self.drop_intake_reply = True
        with self.assertRaises(RemoteDisconnected):
            self.codex.post("rooms/dfx/intake", body, operation_id="lost-response")
        before = self.recall("DFX 连接池")["items"]
        self.assertEqual(len(before), 1)
        receipt = self.codex.post("rooms/dfx/intake", body, operation_id="lost-response")
        self.assertEqual(len(self.model_calls), 1)
        self.assertEqual(receipt["candidates"][0]["revision_id"], before[0]["revision_id"])
        with self.store.transaction() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM versions").fetchone()[0], 1)

    def test_policy_changes_can_publish_new_rollout_without_releasing_previous_private_work(self):
        root = self.evidence(ROOT + "；此处不应出现在记忆引用", "room:dfx")
        rollout = self.evidence(ROLL, "room:dfx")
        restricted = self.evidence(LOG, "private")
        self.suggest = [self.draft(ROOT, "root_cause", root), self.draft(ROLL, "rollout", rollout),
                        self.draft(LOG, "raw_log", restricted), self.draft(NOTE, "note", action="private")]
        first_body = {"record": "\n".join((ROOT, ROLL, LOG, NOTE)), "evidence_ids": [root, rollout, restricted]}
        with self.assertRaises(HTTPError) as scope_bypass:
            self.codex.post("evidence", {"scope": "room:dfx", "source": "test:restricted", "quote": LOG})
        self.assertEqual(scope_bypass.exception.code, 403)
        first = self.codex.post("rooms/dfx/intake", first_body, operation_id="first")
        replay = self.codex.post("rooms/dfx/intake", first_body, operation_id="first")
        self.assertEqual(first, replay)
        self.assertEqual(len(self.model_calls), 1)
        self.assertEqual([row["state"] for row in first["candidates"]], ["shared", "pending", "private", "private"])
        self.assertEqual(first["candidates"][0]["credential"], "codex")
        self.assertEqual(first["candidates"][0]["decision_member_version"], 2)
        view = self.recall("DFX 连接池 灰度 internal_raw_log personal_note")
        self.assertEqual([row["assertion"] for row in view["items"]], [ROOT])
        self.assertEqual(view["items"][0]["quote"], ROOT)
        citation = self.dsh.post(f"evidence/{view['items'][0]['evidence_id']}/read", {})["citation"]
        self.assertEqual(citation["source_evidence_id"], root)
        self.assertEqual(citation["span"]["byte_end"] - citation["span"]["byte_start"], len(ROOT.encode()))
        with self.assertRaises(HTTPError) as bypass:
            self.codex.post("memories", {"key": "shortcut", "scope": "room:dfx", "evidence_id": root,
                                         "assertion": ROOT, "allow_declared": True})
        self.assertEqual(bypass.exception.code, 409)

        proposed = self.lead.post("rooms/dfx/position/propose", {
            "expected_version": 1, "profile": {"categories": ["root_cause", "rollout"]},
            "reason": "The room follows deployment verification",
        })
        self.lead.post("rooms/dfx/position/decide", {"version": proposed["version"], "approve": True})
        self.human.post("rooms/dfx/member-position/update", {
            "expected_version": 2, "profile": {"grants": {"root_cause": "room", "rollout": "room"}},
            "reason": "I authorize future rollout verification results",
        })
        latest = self.evidence(ROLL2, "room:dfx")
        self.suggest = [self.draft(ROLL2, "rollout", latest)]
        new = self.pi.post("rooms/dfx/intake", {"record": ROLL2, "evidence_ids": [latest]}, operation_id="rollout")
        new = new["candidates"][0]
        self.assertEqual((new["state"], new["credential"], new["room_version"], new["member_version"]),
                         ("shared", "pi", 2, 3))
        updated = self.recall("DFX 灰度 rollout-two")
        self.assertEqual({row["assertion"] for row in updated["items"]}, {ROOT, ROLL2})
        with self.assertRaises(HTTPError) as unauthorized:
            self.dsh.post(f"rooms/dfx/intake/{first['intake_id']}/read", {})
        self.assertEqual(unauthorized.exception.code, 404)
        self.codex.post(f"evidence/{root}/withdraw", {})
        fresh = self.dsh.post(f"contexts/{updated['context_id']}/refresh", {"generation": updated["generation"]})
        self.assertIn(first["candidates"][0]["revision_id"], fresh["remove"])
        self.assertEqual(fresh["order"], [new["revision_id"]])

    def test_human_once_always_feedback_and_private_override(self):
        source = self.evidence(ROOT, "room:dfx")
        self.suggest = [self.draft(ROOT, "root_cause", source, "review")]
        body = {"record": ROOT, "evidence_ids": [source]}
        draft = self.codex.post("rooms/dfx/intake", body, operation_id="review-one")["candidates"][0]
        decision = f"rooms/dfx/candidates/{draft['id']}/decide"
        with self.assertRaises(HTTPError) as agent:
            self.pi.post(decision, {"choice": "once"})
        self.assertEqual(agent.exception.code, 403)
        edited = {"choice": "once", "excerpt": "连接池过载导致请求排队"}
        with self.assertRaises(HTTPError):
            self.human.post(decision, {"choice": "once", "excerpt": "没有在草稿里出现的文字"})
        first = self.human.post(decision, edited)
        self.assertEqual(first, self.human.post(decision, edited))
        saved = first["candidates"][0]
        self.assertEqual(saved["decision_member_version"], 2)
        self.assertEqual((saved["text"], saved["confirmed_text"]), (ROOT, edited["excerpt"]))
        self.assertEqual([item["assertion"] for item in self.recall("连接池过载")["items"]], [edited["excerpt"]])

        rejected = self.pi.post("rooms/dfx/intake", body, operation_id="review-two")["candidates"][0]
        self.human.post(f"rooms/dfx/candidates/{rejected['id']}/decide", {"choice": "dismiss"})
        self.suggest = [self.draft(ROOT, "root_cause", source)]
        hidden = self.pi.post("rooms/dfx/intake", {**body, "task_context": "这次先留给我"},
                              operation_id="private")["candidates"][0]
        self.assertEqual(hidden["state"], "private")
        feedback = self.model_calls[-1]["feedback"]
        self.assertEqual({row["decision_kind"] for row in feedback}, {"once", "dismiss"})
        self.assertEqual({row["decision_kind"]: row["narrowed"] for row in feedback}, {"once": 1, "dismiss": 0})

    def test_rechecks_profiles_after_the_model_and_refuses_unshareable_support(self):
        source = self.evidence(ROOT, "private")
        self.suggest = [self.draft(ROOT, "root_cause", source)]
        body = {"record": ROOT, "evidence_ids": [source]}
        self.before_model_result = lambda: self.human.post("rooms/dfx/member-position/update", {
            "expected_version": 2, "profile": {"grants": {"root_cause": "room"}}, "reason": "changed during model call",
        })
        with self.assertRaises(HTTPError) as raced:
            self.codex.post("rooms/dfx/intake", body, operation_id="race")
        self.assertEqual(raced.exception.code, 409)
        self.before_model_result = None
        pending = self.codex.post("rooms/dfx/intake", body, operation_id="race")["candidates"][0]
        self.assertEqual(pending["state"], "pending")
        with self.assertRaises(HTTPError) as restricted:
            self.human.post(f"rooms/dfx/candidates/{pending['id']}/decide", {"choice": "always"})
        self.assertEqual(restricted.exception.code, 422)
        self.assertEqual(self.recall("DFX 连接池")["items"], [])

    def test_legacy_workspace_evidence_cannot_supply_managed_room_sharing(self):
        legacy = self.codex.post("evidence", {"scope": "team", "source": "test:legacy", "quote": ROOT,
                                              "evidence_mode": "quote"})["evidence_id"]
        self.suggest = [self.draft(ROOT, "root_cause", legacy)]
        pending = self.codex.post("rooms/dfx/intake", {"record": ROOT, "evidence_ids": [legacy]},
                                  operation_id="legacy-evidence")["candidates"][0]
        self.assertEqual(pending["state"], "pending")
        decision = f"rooms/dfx/candidates/{pending['id']}/decide"
        with self.assertRaises(HTTPError) as rejected:
            self.human.post(decision, {"choice": "once"})
        self.assertEqual(rejected.exception.code, 422)
        scoped = self.evidence(ROOT, "room:dfx")
        approved = self.human.post(decision, {"choice": "once", "support_id": scoped})["candidates"][0]
        self.assertEqual(approved["state"], "shared")
        self.assertEqual([item["assertion"] for item in self.recall("DFX 连接池")["items"]], [ROOT])


    def test_human_always_creates_a_new_grant_and_restricts_maintainer_audience(self):
        self.lead.post("rooms/dfx/members", {"principal": "alice", "role": "maintainer"})
        self.human.post("rooms/dfx/member-position/update", {
            "expected_version": 2, "profile": {}, "reason": "Start with no grants",
        })
        evidence = self.evidence(ROOT, "room:dfx")
        record = {"record": ROOT, "evidence_ids": [evidence]}
        self.suggest = [self.draft(ROOT, "root_cause", evidence, audience="maintainers")]
        draft = self.codex.post("rooms/dfx/intake", record, operation_id="narrow")["candidates"][0]
        self.assertEqual(draft["state"], "pending")
        saved = self.human.post(f"rooms/dfx/candidates/{draft['id']}/decide", {"choice": "always"})
        self.assertEqual(saved["candidates"][0]["decision_member_version"], 4)
        self.assertEqual(self.recall("DFX 连接池")["items"], [])
        visible = self.pi.post("contexts", {"query": ROOT, "room_id": "dfx", "shared_only": True})
        self.assertEqual([row["assertion"] for row in visible["items"]], [ROOT])
        grant = self.pi.post("rooms/dfx/member-position/read", {})["current"]["profile"]["grants"]
        self.assertEqual(grant, {"root_cause": "maintainers"})
        self.suggest = [self.draft(ROOT, "root_cause", evidence, audience="room")]
        broader = self.pi.post("rooms/dfx/intake", record, operation_id="broader")["candidates"][0]
        self.assertEqual(broader["state"], "pending")
        self.assertEqual(self.recall("DFX 连接池")["items"], [])
