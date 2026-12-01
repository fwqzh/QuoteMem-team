import json
import os
import random
import select
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from hashlib import sha256
from http.client import RemoteDisconnected
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from quotemem_team import delivery, journal, memory_index, rooms, sharing
from quotemem_team.__main__ import handler
from quotemem_team.client import apply_context_patch
from quotemem_team.migrations import SCHEMA_VERSION, apply_statements
from quotemem_team.quotemem import read_quote
from quotemem_team.store import Problem, Store, encode


class WorkspaceTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.store = Store(Path(temporary.name) / "team-authority")
        self.addCleanup(self.store.close)
        self.alice = self.store.member("project", "alice", "member")
        self.bob = self.store.member("project", "bob", "member")
        server = ThreadingHTTPServer(("127.0.0.1", 0), handler(self.store))
        thread = threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.base = f"http://127.0.0.1:{server.server_port}/v1/workspaces"

    def post(self, actor, route, body, *, status=200, operation=None, workspace="project"):
        headers = {"Authorization": f"Bearer {actor}", "Content-Type": "application/json"}
        if operation:
            headers["Idempotency-Key"] = operation
        request = Request(
            f"{self.base}/{workspace}/{route}", encode(body).encode(), headers, method="POST"
        )
        try:
            response = urlopen(request, timeout=3)
        except HTTPError as error:
            response = error
        with response:
            if isinstance(status, tuple):
                self.assertIn(response.status, status)
            else:
                self.assertEqual(response.status, status)
            return json.load(response)

    def source(self, actor, scope="team"):
        return self.post(actor, "evidence", {"quote": "Observed migration", "source": "log:12",
                                               "scope": scope, "evidence_mode": "quote"})["evidence_id"]

    def memory(self, actor, source, key, assertion, scope="team", **fields):
        receipt = self.post(actor, "memories", {"key": key, "assertion": assertion, "allow_declared": True,
                                                "evidence_id": source, "scope": scope, **fields})
        if receipt.get("state") == "proposed":
            self.post(actor, f"memories/{receipt['revision_id']}/confirm", {})
        return receipt

    def test_posting_scores_match_authority_with_unicode_and_special_candidates(self):
        source = self.source(self.alice)
        self.memory(self.alice, source, "incident", "Ｆｏｏ root issue 根因")
        self.memory(self.alice, source, "foo-log", "foo foo")
        self.memory(self.alice, source, "required", "unrelated required reading")
        self.memory(self.alice, source, "decision", "weekly review", kind="decision")
        with self.store.transaction() as db:
            actor = self.store.authenticate(db, "project", f"Bearer {self.bob}")
            options = {"shared_only": True, "required_keys": ("required",), "max_items": 10}
            projected = self.store.select(db, actor, "FOO foo 根因", 8192, **options)
            coverage = memory_index.coverage(db, "project")
            self.assertTrue(coverage["ready"])
            with patch.object(memory_index, "coverage", return_value={**coverage, "ready": False}):
                fallback = self.store.select(db, actor, "FOO foo 根因", 8192, **options)
        self.assertEqual(projected, fallback)
        self.assertEqual([item["key"] for item in projected], ["required", "incident", "foo-log", "decision"])
        self.assertTrue(all("lexical_score" not in item for item in projected))

    def test_room_projection_detects_lag_and_rechecks_authoritative_scope(self):
        admin = self.store.member("project", "lead", "admin")
        for room in ("dfx", "other"):
            self.post(admin, "rooms", {"room_id": room})
            self.post(admin, f"rooms/{room}/members", {"principal": "bob", "role": "member"})
        source = self.source(admin, "room:dfx")
        dfx = self.memory(admin, source, "dfx", "rootcause", "room:dfx")
        other = self.memory(admin, self.source(admin, "room:other"), "other", "rootcause", "room:other")
        with self.store.transaction(write=True) as db:
            reader = self.store.authenticate(db, "project", f"Bearer {self.bob}")
            current = memory_index.coverage(db, "project")
            self.assertTrue(current["ready"])
            db.execute("INSERT INTO memory_postings VALUES (?,?,?,?,?)",
                       ("project", "room:dfx", "", "text:rootcause", other["revision_id"]))
            result = self.store.select(db, reader, "rootcause", 4096, shared_only=True, room="dfx")
            self.assertEqual([item["revision_id"] for item in result], [dfx["revision_id"]])
            db.execute("UPDATE memories SET current=NULL WHERE id=?", (dfx["memory_id"],))
            db.execute("UPDATE memories SET current=? WHERE id=?", (dfx["revision_id"], dfx["memory_id"]))
            db.execute("DELETE FROM memory_postings WHERE revision_id=?", (dfx["revision_id"],))
            journal.compact(db, "project", 0)
            lagged = memory_index.coverage(db, "project")
            self.assertGreater(lagged["authority_seq"], current["authority_seq"])
            self.assertEqual(lagged["indexed_through"], current["indexed_through"])

        view = self.post(self.bob, "contexts", {"query": "rootcause", "room_id": "dfx", "shared_only": True})
        self.assertEqual([item["revision_id"] for item in view["items"]], [dfx["revision_id"]])
        self.post(admin, f"evidence/{source}/withdraw", {})
        delta = self.post(self.bob, f"contexts/{view['context_id']}/refresh", {"generation": 1})
        self.assertEqual(delta["remove"], [dfx["revision_id"]])
        with self.store.transaction(write=True) as db:
            self.assertFalse(memory_index.coverage(db, "project")["ready"])
            memory_index.rebuild_projection(db, "project")
            self.assertTrue(memory_index.coverage(db, "project")["ready"])
        fresh = self.post(self.bob, "contexts", {"query": "rootcause", "room_id": "dfx", "shared_only": True})
        self.assertEqual(fresh["items"], [])

    def test_room_and_member_position_history_is_scoped_and_human_confirmed(self):
        admin = self.store.member("project", "lead", "admin")
        admin_human = self.store.issue_credential("project", "lead", "human", "personal")
        alice_human = self.store.issue_credential("project", "alice", "human", "personal")
        codex = self.store.issue_credential("project", "alice", "agent", "codex")
        pi = self.store.issue_credential("project", "alice", "agent", "pi")
        self.post(admin, "rooms", {"room_id": "dfx", "position": {
            "purpose": "Verified troubleshooting", "categories": ["root_cause"],
        }})
        room = "rooms/dfx"
        self.post(admin, f"{room}/members", {"principal": "alice", "role": "member"})
        self.post(admin, f"{room}/members", {"principal": "bob", "role": "member"})
        position = f"{room}/position"
        member = f"{room}/member-position"
        draft = {"expected_version": 1, "profile": {"categories": ["root_cause", "rollout"]},
                 "reason": "The room now follows deployment verification"}
        self.assertEqual(self.post(codex, f"{position}/propose", draft)["version"], 2)
        self.assertEqual(self.post(self.bob, f"{position}/read", {})["current"]["version"], 1)
        self.assertEqual(len(self.post(self.bob, f"{position}/read", {})["versions"]), 1)
        approval = {"version": 2, "approve": True}
        self.post(admin, f"{position}/decide", approval, status=403)
        self.post(alice_human, f"{position}/decide", approval, status=403)
        self.assertEqual(self.post(admin_human, f"{position}/decide", approval)["state"], "current")
        self.assertEqual([r["state"] for r in self.post(pi, f"{position}/read", {})["versions"]],
                         ["current", "past"])

        preferences = {"expected_version": 1, "profile": {
            "grants": {"rollout": "room"}, "private_categories": ["raw_log"],
        }, "reason": "Share results and keep the raw logs restricted"}
        proposal = self.post(codex, f"{member}/propose", preferences)
        self.assertEqual(proposal["author_credential"], "codex")
        self.post(pi, f"{member}/decide", approval, status=403)
        self.post(pi, f"{member}/update", preferences, status=403)
        self.post(alice_human, f"{member}/decide", approval)
        self.assertEqual(self.post(pi, f"{member}/read", {})["current"]["profile"]["grants"],
                         {"rollout": "room"})
        self.assertEqual(self.post(self.bob, f"{member}/read", {})["current"]["profile"]["grants"], {})
        self.post(alice_human, f"{member}/update", preferences, status=409)

        self.post(admin, f"{room}/members", {"principal": "alice", "role": "remove"})
        self.post(pi, f"{member}/read", {}, status=404)
        self.post(admin, f"{room}/members", {"principal": "alice", "role": "member"})
        self.assertEqual(self.post(pi, f"{member}/read", {})["current"]["profile"]["grants"], {})
        self.assertTrue(self.store.revoke_member("project", "alice"))
        self.store.member("project", "alice", "member")
        self.post(pi, "identity", {}, status=401)
        self.post(alice_human, "identity", {}, status=401)

    def test_room_position_approval_rechecks_evidence_and_base_version(self):
        admin = self.store.member("project", "lead", "admin")
        human = self.store.issue_credential("project", "lead", "human", "personal")
        self.post(admin, "rooms", {"room_id": "dfx"})
        route = "rooms/dfx/position"
        private = self.source(admin, scope="private")
        visible = self.source(admin, scope="room:dfx")
        draft = {"expected_version": 1, "profile": {"purpose": "DFX evidence"}, "reason": "Scope the room"}
        self.post(admin, f"{route}/propose", {**draft, "evidence_ids": [private]}, status=422)
        first = self.post(admin, f"{route}/propose", {**draft, "evidence_ids": [visible]})
        second = self.post(admin, f"{route}/propose", draft)
        third = self.post(admin, f"{route}/propose", draft)
        self.post(admin, f"evidence/{visible}/withdraw", {})
        self.post(human, f"{route}/decide", {"version": first["version"], "approve": True}, status=404)
        self.post(human, f"{route}/decide", {"version": second["version"], "approve": True})
        self.post(human, f"{route}/decide", {"version": third["version"], "approve": True}, status=409)

    def test_existing_rooms_get_initial_positions_on_migration(self):
        with self.store.transaction(write=True) as db:
            self.restore_v8_positions(db)
            db.execute("PRAGMA user_version=8")
        Store(self.store.root).close()
        self.assertEqual(self.post(self.alice, "rooms/team/position/read", {})["current"]["version"], 1)
        member = self.post(self.bob, "rooms/team/member-position/read", {})["current"]
        self.assertEqual((member["version"], member["subject"], member["profile"]["grants"]), (1, "bob", {}))

    def test_revoke_and_rotate_workspace_credentials(self):
        source = self.source(self.alice, "private")
        context = self.post(self.alice, "contexts", {"query": "migration"})
        route = f"contexts/{context['context_id']}/refresh"
        version = {"generation": context["generation"]}
        self.assertTrue(self.store.revoke_member("project", "alice"))
        self.assertFalse(self.store.revoke_member("project", "alice"))
        self.post(self.alice, route, version, status=401)
        self.post(self.alice, "evidence", {"quote": "more", "source": "log"}, status=401)
        self.post(self.bob, route, version, status=404)
        new_token = self.store.member("project", "alice", "member")
        self.post(new_token, route, version)
        self.post(new_token, f"evidence/{source}/read", {})
        self.post(self.alice, route, version, status=401)

    def test_join_rolls_back_a_conflicting_batch_and_preserves_member_credentials(self):
        command = [sys.executable, "-m", "quotemem_team", "--data-dir", str(self.store.root),
                   "join", "project", "--members"]
        failed = subprocess.run(command + ["new:member", "alice:admin"], capture_output=True, text=True, timeout=5)
        self.assertEqual((failed.returncode, failed.stdout, failed.stderr), (1, "", "member_already_exists\n"))
        with self.store.transaction() as db:
            self.assertIsNone(db.execute("SELECT 1 FROM members WHERE principal='new'").fetchone())
        self.assertEqual(self.post(self.alice, "identity", {})["role"], "member")
        succeeded = subprocess.run(command + ["new:member"], check=True, capture_output=True, text=True, timeout=5)
        entry = json.loads(succeeded.stdout)
        config = entry["mcp_config"]
        bundle = Path(entry["dsh_bundle"])
        manifest = json.loads((bundle / "package.json").read_text())
        self.assertTrue((bundle / manifest["dsh"]["bundle"]["patch"]).is_file())
        self.assertEqual((config["transport"], config["serverName"]), ("stdio", "quotemem-team"))
        env = config["env"]
        self.assertTrue(entry["token"] == env["TEAM_TOKEN"])
        self.assertEqual(self.post(entry["token"], "identity", {})["principal"], "new")

    def test_provenance_kind_comes_from_import_metadata(self):
        evidence = self.post(self.alice, "evidence", {
            "source": "quotemem:claimed-revision", "quote": "registered by a client", "scope": "team",
        })
        read = self.post(self.bob, f"evidence/{evidence['evidence_id']}/read", {})
        self.assertEqual(read["provenance"], {"kind": "declared"})

    def test_room_proposals_require_verification_or_an_explicit_override_and_hide_drafts(self):
        author = self.store.member("project", "alice", "admin")
        self.post(author, "rooms", {"room_id": "backend"})
        self.post(author, "rooms/backend/members", {"principal": "bob", "role": "member"})
        scope = "room:backend"
        proof = self.post(author, "evidence", {"scope": scope, "source": "quotemem:unverified-claim",
                                              "quote": "Never shared proof text", "evidence_mode": "attestation"})
        body = {**proof, "scope": scope, "kind": "decision", "key": "migration", "assertion": "migration approved"}
        task, accepted = self.task(author, "A separate optional task")
        bypass = self.post(author, f"tasks/{task}/contribute", {"expected_generation": accepted["generation"],
                                                            "memories": [body]}, status=422)
        self.assertEqual(bypass, {"error": "room_publication_required"})
        self.assertEqual(self.post(author, "memories", body, status=422), {"error": "verified_evidence_required"})
        proposed = self.post(author, "memories", {**body, "allow_declared": True})
        version, memory = proposed["revision_id"], proposed["memory_id"]
        self.assertEqual(proposed["state"], "proposed")
        owned = self.post(author, f"memories/{memory}/history", {})["versions"][0]
        self.assertEqual((owned["state"], owned["kind"]), ("proposed", "decision"))
        self.post(self.bob, f"memories/{memory}/history", {}, status=404)
        confirm = f"memories/{version}/confirm"
        self.assertEqual(self.post(self.bob, confirm, {}, status=404),
                         self.post(self.bob, f"memories/{'0' * 32}/confirm", {}, status=404))
        view = self.post(self.bob, "contexts", {"query": "migration"})
        self.assertEqual(view["items"], [])
        receipt = self.post(author, confirm, {})
        self.assertEqual(receipt["state"], "confirmed")
        self.assertEqual(self.post(author, confirm, {}), receipt)
        route = f"contexts/{view['context_id']}/refresh"
        patch = self.post(self.bob, route, {"generation": 1})
        item = patch["upsert"][0]
        self.assertEqual((item["revision_id"], item["memory_kind"], item["evidence_mode"]),
                         (version, "decision", "attestation"))
        self.assertFalse(item["evidence_verified"])
        self.assertFalse({"source", "quote"} & item.keys())
        self.assertFalse({"source", "quote"} & self.post(self.bob, f"evidence/{proof['evidence_id']}/read", {}).keys())

        verified = self.post(author, "evidence", {"scope": scope, "source": "fixture:verified-reference",
                                                 "quote": "Separate verified source"})["evidence_id"]
        with self.store.transaction(write=True) as db:
            db.execute("INSERT INTO quotemem_bindings VALUES (?,?,?,?,?,?)",
                       (verified, "http://127.0.0.1:8765", "alice", "memory", "revision", 0))
        followup = self.post(author, "memories", {**body, "key": "migration-followup", "evidence_id": verified,
                                                  "depends_on": [version]})
        self.post(author, f"memories/{followup['revision_id']}/confirm", {})
        current = self.post(self.bob, route, {"generation": 2})
        linked = current["upsert"][0]
        self.assertTrue(linked["evidence_verified"])
        self.assertEqual(linked["source"], "fixture:verified-reference")
        self.assertNotIn("quote", linked)
        self.post(author, f"memories/{version}/withdraw", {})
        gone = self.post(self.bob, route, {"generation": 3})
        self.assertEqual(set(gone["remove"]), {version, followup["revision_id"]})
        self.post(author, confirm, {}, status=404)

    def test_a_private_source_snapshot_stays_fixed_and_withdraws_with_its_source(self):
        author = self.store.member("project", "alice", "admin")
        self.post(author, "rooms", {"room_id": "backend"})
        self.post(author, "rooms/backend/members", {"principal": "bob", "role": "member"})
        origin = self.source(author, "private")
        with self.store.transaction(write=True) as db:
            db.execute("INSERT INTO quotemem_bindings VALUES (?,?,?,?,?,?)",
                       (origin, "http://127.0.0.1:8765", "alice", "memory", "revision", 0))
        original = self.memory(author, origin, "internal", "migration original", scope="private")
        request = {"scope": "room:backend", "key": "migration", "source_revision_id": original["revision_id"]}
        self.post(self.bob, "memories", request, status=404)
        draft = self.post(author, "memories", request)
        snapshot = self.post(author, f"memories/{draft['memory_id']}/history", {})["versions"][0]["evidence_id"]
        self.post(self.bob, f"evidence/{snapshot}/read", {}, status=404)
        current = self.post(author, f"memories/{draft['revision_id']}/confirm", {})
        self.assertEqual(current["state"], "confirmed")
        proof = self.post(self.bob, f"evidence/{snapshot}/read", {})
        self.assertEqual(proof["source"], "log:12")
        self.assertEqual(proof["provenance"], {"kind": "quotemem"})
        self.assertNotIn("quote", proof)
        self.post(self.bob, f"evidence/{origin}/read", {}, status=404)
        self.memory(author, origin, "internal", "migration private edit", scope="private",
                    expected_revision_id=original["revision_id"])
        view = self.post(self.bob, "contexts", {"query": "migration", "max_items": 1})
        self.assertEqual([(item["revision_id"], item["assertion"]) for item in view["items"]],
                         [(draft["revision_id"], "migration original")])
        with self.store.transaction() as db:
            self.assertEqual(db.execute("SELECT quote FROM evidence WHERE id=?", (snapshot,)).fetchone()[0], "")
        self.post(author, f"evidence/{origin}/withdraw", {})
        route = f"contexts/{view['context_id']}/refresh"
        self.assertEqual(self.post(self.bob, route, {"generation": 1})["remove"], [draft["revision_id"]])
        self.post(self.bob, f"evidence/{snapshot}/read", {}, status=404)

    def test_withdrawal_cannot_reopen_an_earlier_empty_head_for_confirmation(self):
        proof = self.source(self.alice)
        body = {"scope": "team", "evidence_id": proof, "key": "migration", "allow_declared": True}
        first = self.post(self.alice, "memories", {**body, "assertion": "migration stale"})
        accepted = self.post(self.alice, "memories", {**body, "assertion": "migration accepted"})
        self.post(self.alice, f"memories/{accepted['revision_id']}/confirm", {})
        self.post(self.alice, f"memories/{accepted['revision_id']}/withdraw", {})
        self.assertEqual(self.post(self.alice, f"memories/{first['revision_id']}/confirm", {}, status=409),
                         {"error": "revision_conflict"})
        self.assertEqual(self.post(self.bob, "contexts", {"query": "migration"})["items"], [])

    def test_context_delivery_audit_only_exposes_owned_shared_versions(self):
        shared = self.memory(self.alice, self.source(self.alice), "decision", "migration room DECISION")
        personal = self.memory(self.bob, self.source(self.bob, "private"), "secret", "migration PERSONAL", scope="private")
        scope = {"query": "migration", "shared_only": True}
        view = self.post(self.bob, "contexts", scope)
        self.assertEqual([item["revision_id"] for item in view["items"]], [shared["revision_id"]])
        self.memory(self.bob, self.source(self.bob, "private"), "another", "migration NEW PRIVATE", scope="private")
        delta = self.post(self.bob, f"contexts/{view['context_id']}/refresh", {"generation": 1})
        self.assertEqual((delta["generation"], delta["upsert"]), (1, []))
        own = self.post(self.alice, "memories/mine", {})["items"]
        self.assertEqual([item["revision_id"] for item in own], [shared["revision_id"]])
        route = f"memories/{shared['revision_id']}/readers"
        reader = self.post(self.alice, route, {})["items"][0]
        self.assertEqual((reader["principal"], reader["context_id"], reader["generation"]),
                         ("bob", view["context_id"], 1))
        self.assertEqual(self.post(self.bob, route, {}, status=404),
                         self.post(self.bob, f"memories/{personal['revision_id']}/readers", {}, status=404))
        self.post(self.alice, f"memories/{shared['revision_id']}/withdraw", {})
        record = self.post(self.alice, "memories/mine", {})["items"][0]
        self.assertEqual((record["state"], record["assertion"]), ("withdrawn", None))
        self.assertEqual(len(self.post(self.alice, route, {})["items"]), 1)

    def test_role_scoped_reads_and_replay_follow_current_membership(self):
        author = self.store.member("project", "alice", "reviewer")
        reviewer = self.store.member("project", "carol", "reviewer")
        admin = self.store.member("project", "operator", "admin")
        selector = {"query": "migration"}
        unaffected = self.post(self.bob, "contexts", selector)
        source_body = {"scope": "role:reviewer", "source": "review:1", "quote": "review details",
                       "evidence_mode": "quote"}
        source = self.post(author, "evidence", source_body, operation="review-evidence")
        memory_body = {**source, "scope": "role:reviewer", "key": "migration-gate",
                       "assertion": "migration needs review",
                       "allow_declared": True, "lesson": {"applicability": "staging only"}}
        memory = self.post(author, "memories", memory_body, operation="review-memory")
        self.post(author, f"memories/{memory['revision_id']}/confirm", {})
        evidence_route = f"evidence/{source['evidence_id']}/read"
        history = f"memories/{memory['memory_id']}/history"
        self.assertEqual(self.post(reviewer, evidence_route, {})["quote"], "review details")
        self.assertEqual(self.post(reviewer, history, {})["versions"][0]["assertion"], memory_body["assertion"])
        for token in (self.bob, admin):
            self.post(token, evidence_route, {}, status=404)
            self.post(token, history, {}, status=404)
        self.post(self.bob, "evidence", source_body, status=422)
        self.post(author, "memories", {**memory_body, "scope": "team"}, status=422)
        self.post(author, "memories", {**memory_body, "scope": "private"}, status=422)
        with patch.object(Store, "select", wraps=Store.select) as select:
            delta = self.post(self.bob, f"contexts/{unaffected['context_id']}/refresh", {"generation": 1})
            self.assertEqual(delta["order"], [])
            select.assert_not_called()

        task_id, task = self.task(author, "Review migration")
        feedback_route = f"lessons/{memory['revision_id']}/feedback"
        feedback = {**source, "task_id": task_id, "outcome": "needs a second pass"}
        self.post(author, feedback_route, feedback, operation="review-feedback")
        self.assertEqual(self.post(reviewer, feedback_route + "/read", {})["items"][0]["outcome"],
                         feedback["outcome"])
        delivery = {"expected_generation": task["generation"], "memories": [
            {**memory_body, "key": "migration-task-result"},
        ], "complete": True}
        self.post(author, f"tasks/{task_id}/contribute", delivery, operation="review-contribution")
        view = self.post(author, "contexts", selector)
        self.assertEqual(len(view["items"]), 2)
        ordinary = self.store.member("project", "alice", "member")
        self.post(author, "identity", {}, status=401)
        route = f"contexts/{view['context_id']}/refresh"
        self.assertEqual(self.post(ordinary, route, {"generation": 1}, status=410),
                         {"error": "context_audience_changed"})
        self.assertEqual(self.post(ordinary, "contexts", selector)["items"], [])
        self.post(ordinary, evidence_route, {}, status=404)
        self.post(ordinary, history, {}, status=404)
        self.post(ordinary, "evidence", source_body, operation="review-evidence", status=404)
        self.post(ordinary, "memories", memory_body, operation="review-memory", status=404)
        self.post(ordinary, feedback_route, feedback, operation="review-feedback", status=404)
        self.post(ordinary, f"tasks/{task_id}/contribute", delivery, operation="review-contribution", status=404)
        self.assertEqual(self.post(ordinary, f"tasks/{task_id}/read", {})["state"], "done")

        peer_view = self.post(reviewer, "contexts", selector)
        self.post(admin, f"evidence/{source['evidence_id']}/restrict", {})
        peer_delta = self.post(reviewer, f"contexts/{peer_view['context_id']}/refresh", {"generation": 1})
        self.assertEqual(peer_delta["order"], [])
        self.assertEqual(len(peer_delta["remove"]), 2)
        self.post(reviewer, history, {}, status=404)

    def test_room_memberships_scope_versions_and_invalidate_old_context_handles(self):
        admin = self.store.member("project", "operator", "admin")
        self.post(self.alice, "rooms", {"room_id": "backend"}, status=403)
        for name in ("backend", "frontend"):
            self.post(admin, "rooms", {"room_id": name})
        self.post(admin, "rooms/backend/members", {"principal": "bob", "role": "member"})
        self.assertEqual({item["room_id"] for item in self.post(self.bob, "rooms/list", {})["items"]},
                         {"team", "backend"})
        backend_source = self.source(admin, "room:backend")
        frontend_source = self.source(admin, "room:frontend")
        backend = self.memory(admin, backend_source, "migration", "migration backend", scope="room:backend")
        frontend = self.memory(admin, frontend_source, "migration", "migration frontend", scope="room:frontend")
        self.post(admin, "memories", {"evidence_id": frontend_source, "scope": "room:backend",
                                      "key": "bad", "assertion": "migration leak"}, status=422)

        query = {"query": "migration"}
        group = self.post(admin, "contexts", query)
        self.assertEqual({item["revision_id"] for item in group["items"]},
                         {backend["revision_id"], frontend["revision_id"]})
        reader = self.post(self.bob, "contexts", query)
        self.assertEqual([item["revision_id"] for item in reader["items"]], [backend["revision_id"]])
        missing = "0" * 32
        for route, absent in ((f"evidence/{frontend_source}/read", f"evidence/{missing}/read"),
                              (f"memories/{frontend['memory_id']}/history", f"memories/{missing}/history"),
                              ("rooms/frontend/members", "rooms/nonexistent/members")):
            self.assertEqual(self.post(self.bob, route, {}, status=404), self.post(self.bob, absent, {}, status=404))
        self.post(self.bob, f"evidence/{frontend_source}/withdraw", {}, status=404)
        self.post(self.bob, "rooms/backend/members", {"principal": "alice", "role": "member"}, status=403)
        self.post(admin, "rooms/frontend/members", {"principal": "bob", "role": "member"})
        route = f"contexts/{reader['context_id']}"
        for action in ("validate", "refresh"):
            self.assertEqual(self.post(self.bob, f"{route}/{action}", {"generation": 1}, status=410),
                             {"error": "context_audience_changed"})
        joined = self.post(self.bob, "contexts", query)
        self.assertEqual({item["revision_id"] for item in joined["items"]},
                         {backend["revision_id"], frontend["revision_id"]})

        with self.store.transaction() as db:
            pinned = self.store.authenticate(db, "project", f"Bearer {self.bob}")
            self.post(admin, "rooms/frontend/members", {"principal": "bob", "role": "remove"})
            current = self.memory(admin, frontend_source, "migration", "migration new frontend",
                                  scope="room:frontend", expected_revision_id=frontend["revision_id"])
            pinned_items = self.store.select(db, pinned, "migration", 4096)
            self.assertEqual({item["revision_id"] for item in pinned_items},
                             {backend["revision_id"], frontend["revision_id"]})
        self.assertEqual([item["revision_id"] for item in self.post(self.bob, "contexts", query)["items"]],
                         [backend["revision_id"]])
        self.post(admin, "rooms/frontend/members", {"principal": "bob", "role": "member"})
        self.post(self.bob, f"contexts/{joined['context_id']}/refresh", {"generation": 1}, status=410)
        self.assertIn(current["revision_id"], [item["revision_id"] for item in self.post(self.bob, "contexts", query)["items"]])

    def test_read_snapshot_cannot_mix_old_role_with_new_content(self):
        author = self.store.member("project", "alice", "reviewer")
        reviewer = self.store.member("project", "carol", "reviewer")
        source = self.post(author, "evidence", {
            "scope": "role:reviewer", "source": "review:1", "quote": "migration notes",
        })["evidence_id"]
        first = self.memory(author, source, "release", "migration first", scope="role:reviewer")
        with self.store.transaction() as db:
            pinned = self.store.authenticate(db, "project", f"Bearer {reviewer}")
            downgraded = self.store.member("project", "carol", "member")
            current = self.memory(author, source, "release", "migration second", scope="role:reviewer",
                                  expected_revision_id=first["revision_id"])
            old_snapshot = self.store.select(db, pinned, "migration", 4096)
            self.assertEqual([item["revision_id"] for item in old_snapshot], [first["revision_id"]])

        self.post(reviewer, "contexts", {"query": "migration"}, status=401)
        self.assertEqual(self.post(downgraded, "contexts", {"query": "migration"})["items"], [])
        peer = self.store.member("project", "peer", "reviewer")
        newer = self.post(peer, "contexts", {"query": "migration"})
        self.assertEqual([item["revision_id"] for item in newer["items"]], [current["revision_id"]])

    def test_new_candidate_refresh_and_private_data(self):
        visible = self.source(self.alice)
        self.memory(self.alice, visible, "db", "migration")
        view = self.post(self.bob, "contexts", {"query": "migration SQL", "budget_bytes": 1024})
        route = f"contexts/{view['context_id']}"
        private = self.source(self.alice, "private")
        self.memory(self.alice, private, "draft", "migration SQL", scope="private")
        self.assertEqual(self.post(self.bob, route + "/validate", {"generation": 1})["status"],
                         "valid")
        self.post(self.alice, route + "/validate", {"generation": 1}, status=404)
        self.post(self.bob, "contexts", {"query": "migration"}, workspace="other", status=401)
        inserted = self.memory(self.alice, visible, "new", "migration SQL")
        self.assertEqual(self.post(self.bob, route + "/validate", {"generation": 1})["status"],
                         "refresh_required")
        patch_result = self.post(self.bob, route + "/refresh", {"generation": 1})
        self.assertEqual(patch_result["generation"], 2)
        self.assertEqual(patch_result["order"][0], inserted["revision_id"])
        self.assertEqual(patch_result["remove"], [])
        self.post(self.bob, route + "/refresh", {"generation": 1}, status=409)

    def test_transitive_withdrawal_and_no_private_promotion(self):
        root_evidence = self.source(self.alice)
        root = self.memory(self.alice, root_evidence, "root", "migration A")
        other_evidence = self.source(self.bob)
        child = self.memory(self.bob, other_evidence, "middle", "migration B",
                            depends_on=[root["revision_id"]])
        self.memory(self.bob, other_evidence, "leaf", "migration C",
                    depends_on=[child["revision_id"]])
        self.memory(self.bob, other_evidence, "independent", "migration D")
        secret = self.source(self.alice, "private")
        private = self.memory(self.alice, secret, "private", "migration draft", scope="private")
        self.post(self.alice, "memories", {"key": "promote", "assertion": "migration",
                  "evidence_id": root_evidence, "scope": "team",
                  "allow_declared": True, "depends_on": [private["revision_id"]]}, status=422)
        ctx = self.post(self.bob, "contexts", {"query": "migration"})
        self.assertEqual(len(ctx["items"]), 4)
        self.post(self.alice, f"evidence/{root_evidence}/withdraw", {})
        patch_result = self.post(self.bob, f"contexts/{ctx['context_id']}/refresh", {"generation": 1})
        self.assertEqual(len(patch_result["remove"]), 3)
        self.assertEqual(len(patch_result["order"]), 1)

    @unittest.skipIf(sys.platform == "win32", "pipe readiness requires a Unix host")
    def test_committed_write_replays_after_writer_process_exits_before_reply(self):
        source = self.source(self.alice)
        body = {"key": "cutover", "scope": "team", "evidence_id": source, "assertion": "migration",
                "allow_declared": True}
        script = """
import os
import sys
from http.server import ThreadingHTTPServer
from quotemem_team.__main__ import handler
from quotemem_team.store import Store

class Disconnect(handler(Store(sys.argv[1]))):
    def reply(self, status, body):
        if status == 200:
            os._exit(86)
        super().reply(status, body)

with ThreadingHTTPServer(("127.0.0.1", 0), Disconnect) as server:
    print(server.server_port, flush=True)
    server.serve_forever()
"""
        with subprocess.Popen([sys.executable, "-c", script, str(self.store.root)],
                              stdout=subprocess.PIPE, text=True) as child:
            try:
                self.assertTrue(select.select([child.stdout], [], [], 5)[0])
                port = int(child.stdout.readline())
                request = Request(f"http://127.0.0.1:{port}/v1/workspaces/project/memories",
                                  data=encode(body).encode(), headers={
                                      "Authorization": f"Bearer {self.alice}",
                                      "Content-Type": "application/json", "Idempotency-Key": "lost-write",
                                  })
                with self.assertRaises(RemoteDisconnected):
                    urlopen(request, timeout=5)
                self.assertEqual(child.wait(timeout=5), 86)
            finally:
                if child.poll() is None:
                    child.kill()

        result = self.post(self.alice, "memories", body, operation="lost-write")
        self.assertEqual(result["state"], "proposed")
        self.assertEqual(self.post(self.bob, "contexts", {"query": "migration"})["items"], [])
        self.post(self.alice, f"memories/{result['revision_id']}/confirm", {})
        with self.store.transaction() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM versions").fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT count(*) FROM workspace_events WHERE kind='memory'").fetchone()[0], 1)
        view = self.post(self.bob, "contexts", {"query": "migration"})
        self.assertEqual(view["items"][0]["revision_id"], result["revision_id"])

    def test_compare_and_swap_and_idempotency(self):
        evidence = self.source(self.alice)
        body = {"key": "release", "assertion": "migration", "scope": "team", "evidence_id": evidence,
                "allow_declared": True}
        original = self.post(self.alice, "memories", body, operation="publish-one")
        self.post(self.alice, f"memories/{original['revision_id']}/confirm", {})
        self.assertEqual(self.post(self.alice, "memories", body, operation="publish-one"), original)
        self.post(self.alice, "memories", {**body, "assertion": "changed"},
                  operation="publish-one", status=409)
        expected = {"expected_revision_id": original["revision_id"]}
        self.post(self.bob, "memories", {**body, **expected}, status=403)

        def replace(assertion):
            receipt = self.post(
                self.alice, "memories", {**body, **expected, "assertion": assertion},
                status=(200, 409),
            )
            if "revision_id" not in receipt:
                return receipt
            return self.post(self.alice, f"memories/{receipt['revision_id']}/confirm", {}, status=(200, 409))

        with ThreadPoolExecutor(2) as pool:
            results = list(pool.map(replace, ("migration A", "migration B")))
        self.assertEqual(sum("revision_id" in result for result in results), 1)
        current = self.post(self.alice, "contexts", {"query": "migration"})["items"][0]
        self.assertEqual({r["revision_id"] for r in results if "revision_id" in r}, {current["revision_id"]})

    def task(self, actor, title):
        task = self.post(actor, "tasks", {"title": title})
        route = f"tasks/{task['id']}"
        claimed = self.post(actor, route + "/claim", {"expected_generation": 1})
        return task["id"], claimed

    @staticmethod
    def artifact(name, expected=None):
        return {"name": name, "locator": f"urn:sha256:{'a' * 64}", "sha256": "a" * 64,
                "expected_revision_id": expected}

    def test_shared_tasks_cross_artifact_conflict(self):
        dataset_id, dataset = self.task(self.alice, "Prepare dataset")
        report_id, report = self.task(self.bob, "Write report")
        dataset_path = f"tasks/{dataset_id}/contribute"
        report_path = f"tasks/{report_id}/contribute"
        committed = self.post(self.alice, dataset_path, {
            "expected_generation": dataset["generation"], "artifacts": [self.artifact("data")],
        })
        data_version = committed["artifacts"][0]["revision_id"]
        snapshot = self.post(self.alice, "contexts", {"query": "release", "task_id": report_id})
        report_source = self.source(self.bob)
        report_body = {
            "expected_generation": report["generation"],
            "artifacts": [self.artifact("report")],
            "memories": [{"key": "report_note", "assertion": "release report checked",
                          "evidence_id": report_source, "scope": "team"}],
            "requires_artifacts": [{"task_id": dataset_id, "name": "data", "revision_id": data_version}],
            "complete": True,
        }
        result = self.post(self.bob, report_path, report_body, operation="report-final")
        self.assertEqual(self.post(self.bob, report_path, report_body, operation="report-final"),
                         result)
        conflict = self.post(self.alice, dataset_path, {
            "expected_generation": committed["task"]["generation"],
            "artifacts": [self.artifact("data", data_version)],
        }, status=409)
        self.assertEqual(conflict["error"], "artifact_revalidation_required")
        data = self.post(self.alice, f"tasks/{dataset_id}/artifacts", {})["items"]
        self.assertEqual(data[0]["revision_id"], data_version)
        context_route = f"contexts/{snapshot['context_id']}"
        refreshed = self.post(self.alice, context_route + "/refresh", {"generation": 1})
        self.assertEqual(refreshed["generation"], 2)
        self.assertEqual({item["kind"] for item in refreshed["upsert"] if "kind" in item},
                         {"task", "artifact"})
        self.assertEqual({item["revision_id"] for item in refreshed["upsert"] if "memory_id" in item},
                         {result["memories"][0]["revision_id"]})
        self.assertEqual(len(refreshed["remove"]), 1)

        admin = self.store.member("project", "operator", "admin")
        note_context = self.post(self.alice, "contexts", {"query": "release"})
        self.assertEqual(len(note_context["items"]), 1)
        retirement = f"tasks/{dataset_id}/retire-artifact"
        payload = {"name": "data", "expected_revision_id": data_version}
        self.post(admin, retirement, payload, status=409)
        response = self.post(admin, retirement, {**payload, "cascade": True})
        self.assertEqual({item["name"] for item in response["retired"]}, {"report", "data"})
        self.assertEqual(self.post(self.bob, f"tasks/{report_id}/artifacts", {})["items"], [])
        after = self.post(self.bob, f"tasks/{report_id}/read", {})
        self.assertEqual(after["state"], "needs_review")
        notes = self.post(self.alice, f"contexts/{note_context['context_id']}/refresh",
                          {"generation": 1})
        self.assertEqual(notes["remove"], [note_context["items"][0]["revision_id"]])
        self.post(self.bob, report_path, {"expected_generation": result["task"]["generation"],
                                        "complete": True}, status=409)

    def test_independent_contributions_progress_in_parallel(self):
        first, a = self.task(self.alice, "First")
        second, b = self.task(self.bob, "Second")

        def publish(item):
            token, task_id, task = item
            return self.post(token, f"tasks/{task_id}/contribute", {
                "expected_generation": task["generation"],
                "artifacts": [self.artifact("output")],
            })

        with ThreadPoolExecutor(2) as pool:
            results = list(pool.map(publish, [(self.alice, first, a), (self.bob, second, b)]))
        self.assertEqual({result["task"]["id"] for result in results}, {first, second})

    def test_contribution_rejects_a_batch_that_invalidates_its_own_memory(self):
        task_id, task = self.task(self.alice, "Publish review and input")
        route = f"tasks/{task_id}"
        evidence = self.source(self.alice)
        old = self.memory(self.alice, evidence, "input", "migration input")
        derived = {"key": "review", "assertion": "migration review", "evidence_id": evidence,
                   "scope": "team", "depends_on": [old["revision_id"]]}
        replacement = {"key": "input", "assertion": "migration input revised", "evidence_id": evidence,
                       "scope": "team", "expected_revision_id": old["revision_id"]}
        body = {"expected_generation": task["generation"], "complete": True,
                "artifacts": [self.artifact("report")], "memories": [derived, replacement]}
        failure = self.post(self.alice, route + "/contribute", body, status=409)
        self.assertEqual(failure, {"error": "dependency_replaced_by_write"})
        self.assertEqual(self.post(self.bob, route + "/read", {}), task)
        self.assertEqual(self.post(self.bob, route + "/artifacts", {})["items"], [])
        view = self.post(self.bob, "contexts", {"query": "migration"})
        self.assertEqual([item["revision_id"] for item in view["items"]], [old["revision_id"]])
        repaired = self.post(self.alice, route + "/contribute", {**body, "memories": [derived]})
        self.assertEqual(repaired["task"]["state"], "done")

    def test_assignment_fence_and_atomic_rollback(self):
        task_id, task = self.task(self.alice, "Handoff")
        admin = self.store.member("project", "operator", "admin")
        route = f"tasks/{task_id}"
        reassigned = self.post(admin, route + "/claim", {
            "expected_generation": task["generation"], "assignee": "bob",
        })
        self.post(self.alice, route + "/contribute", {
            "expected_generation": task["generation"], "complete": True,
        }, status=409)
        self.post(self.bob, route + "/contribute", {
            "expected_generation": reassigned["generation"],
            "artifacts": [self.artifact("delivery")],
            "memories": [{"key": "bad", "assertion": "bad", "evidence_id": "missing"}],
        }, status=404)
        self.assertEqual(self.post(self.bob, route + "/artifacts", {})["items"], [])
        self.assertEqual(self.post(self.bob, route + "/read", {}), reassigned)

    def test_private_and_unrelated_task_events_skip_retrieval(self):
        task_id, _ = self.task(self.bob, "My work")
        ctx = self.post(self.bob, "contexts", {"task_id": task_id, "query": "migration"})
        private = self.source(self.alice, "private")
        self.memory(self.alice, private, "secret", "migration", scope="private")
        self.task(self.alice, "Unrelated")
        route = f"contexts/{ctx['context_id']}"
        with patch.object(Store, "select", wraps=Store.select) as select:
            reply = self.post(self.bob, route + "/refresh", {"generation": 1})
            self.assertEqual(reply["generation"], 1)
            select.assert_not_called()
        shared = self.source(self.alice)
        self.memory(self.alice, shared, "team", "migration")
        with patch.object(Store, "select", wraps=Store.select) as select:
            reply = self.post(self.bob, route + "/validate", {"generation": 1})
            self.assertEqual(reply["status"], "refresh_required")
            select.assert_called_once()

    def test_mcp_worker_and_http_client_share_workspace(self):
        evidence = self.source(self.alice)
        commands = [
            {"id": 1, "method": "initialize", "params": {"protocolVersion": "2025-11-25"}},
            {"method": "notifications/initialized"},
            {"id": 2, "method": "tools/list"},
            {"id": 3, "method": "tools/call",
             "params": {"name": "task_create", "arguments": {"title": "MCP task"}}},
            {"id": 4, "method": "tools/call", "params": {"name": "workspace_identity"}},
            {"id": 5, "method": "tools/call", "params": {"name": "task_list"}},
            {"id": 6, "method": "tools/call",
             "params": {"name": "evidence_withdraw", "arguments": {"evidence_id": evidence}}},
        ]
        env = {**os.environ, "TEAM_WORKSPACE": "project", "TEAM_TOKEN": self.alice,
               "TEAM_URL": self.base.removesuffix("/v1/workspaces")}
        output = subprocess.run(
            [sys.executable, "-m", "quotemem_team.mcp"], input="".join(
                encode({"jsonrpc": "2.0", **command}) + "\n" for command in commands
            ), env=env, text=True, capture_output=True, check=True, timeout=10,
        )
        init, tools, result, identity, listing, withdrawal = map(json.loads, output.stdout.splitlines())
        self.assertEqual(init["result"]["protocolVersion"], "2025-11-25")
        self.assertIn("task_create", {tool["name"] for tool in tools["result"]["tools"]})
        task = result["result"]["structuredContent"]
        self.assertEqual(identity["result"]["structuredContent"],
                         {"workspace": "project", "principal": "alice", "role": "member"})
        self.assertEqual(listing["result"]["structuredContent"]["items"][0]["id"], task["id"])
        self.assertEqual(self.post(self.bob, f"tasks/{task['id']}/read", {}), task)
        self.assertTrue(withdrawal["result"]["structuredContent"]["withdrawn"])
        self.post(self.bob, f"evidence/{evidence}/read", {}, status=404)

    def test_task_discovery_filters_before_paginating_and_supports_claim(self):
        admin = self.store.member("project", "operator", "admin")
        other = self.store.member("other", "worker", "member")
        source = self.source(self.alice)
        proposal = self.post(self.alice, "proposals", {"title": "Restricted", "evidence_id": source})
        hidden = self.post(admin, f"proposals/{proposal['proposal_id']}/adopt", {})
        self.post(other, "tasks", {"title": "Foreign"}, workspace="other")
        visible = [self.post(self.alice, "tasks", {"title": title})
                   for title in ("Run tests", "Check notes")]
        visible.sort(key=lambda item: item["id"])
        self.post(self.alice, f"evidence/{source}/restrict", {})
        first = self.post(self.bob, "tasks/list", {"limit": 1})
        self.assertEqual(first["next_after"], visible[0]["id"])
        self.assertEqual(first["items"][0]["id"], visible[0]["id"])
        second = self.post(self.bob, "tasks/list", {"after": first["next_after"], "limit": 1})
        self.assertIsNone(second["next_after"])
        self.assertEqual(second["items"][0]["id"], visible[1]["id"])
        self.post(self.bob, f"tasks/{hidden['id']}/claim", {"expected_generation": 1}, status=404)
        self.post(self.bob, f"tasks/{visible[0]['id']}/claim", {"expected_generation": 1})
        self.assertEqual(self.post(self.bob, "tasks/list", {})["items"][0]["id"], visible[1]["id"])
        active = self.post(self.bob, "tasks/list", {"state": "active"})
        self.assertEqual(active["items"][0]["assignee"], "bob")
        self.store.revoke_member("project", "bob")
        self.post(admin, f"tasks/{visible[0]['id']}/claim",
                  {"expected_generation": 2, "assignee": "bob"}, status=404)

    def test_history_and_cache_after_evidence_restriction(self):
        source = self.source(self.alice)
        first = self.memory(self.alice, source, "release", "migration old")
        second = self.memory(self.alice, source, "release", "migration new",
                             expected_revision_id=first["revision_id"])
        history = f"memories/{first['memory_id']}/history"
        rows = self.post(self.bob, history, {})["versions"]
        self.assertEqual([row["revision_id"] for row in rows],
                         [second["revision_id"], first["revision_id"]])
        view = self.post(self.bob, "contexts", {"query": "migration"})
        self.post(self.alice, f"evidence/{source}/restrict", {})
        self.post(self.bob, history, {}, status=404)
        self.post(self.bob, f"evidence/{source}/read", {}, status=404)
        refreshed = self.post(self.bob, f"contexts/{view['context_id']}/refresh", {"generation": 1})
        self.assertEqual(refreshed["remove"], [second["revision_id"]])
        self.assertEqual(self.post(self.alice, f"evidence/{source}/read", {})["scope"], "private")

    def test_term_filter_tracks_both_heads_and_declared_dependents(self):
        e = self.source(self.alice)
        upstream = self.memory(self.alice, e, "config", "dry run")
        view = self.post(self.bob, "contexts", {"query": "migration"})
        route = f"contexts/{view['context_id']}"
        upstream = self.memory(self.alice, e, "config", "live run",
                               expected_revision_id=upstream["revision_id"])
        with patch.object(Store, "select", wraps=Store.select) as select:
            self.assertEqual(self.post(self.bob, route + "/validate", {"generation": 1})["status"],
                             "valid")
            select.assert_not_called()
        self.memory(self.alice, e, "rollout", "migration",
                    depends_on=[upstream["revision_id"]])
        second = self.post(self.bob, "contexts", {"query": "migration"})
        self.memory(self.alice, e, "config", "changed settings",
                    expected_revision_id=upstream["revision_id"])
        reply = self.post(self.bob, f"contexts/{second['context_id']}/refresh", {"generation": 1})
        self.assertEqual(len(reply["remove"]), 1)
        self.assertEqual(reply["order"], [])

    def test_replacing_a_prerequisite_cannot_depend_on_its_own_descendant(self):
        evidence = self.source(self.alice)
        head = self.memory(self.alice, evidence, "release", "migration start")
        followup = self.memory(self.alice, evidence, "review", "migration review",
                               depends_on=[head["revision_id"]])
        proposed = self.post(self.alice, "memories", {
            "scope": "team", "key": "release", "assertion": "migration selected",
            "evidence_id": evidence, "expected_revision_id": head["revision_id"],
            "allow_declared": True, "depends_on": [followup["revision_id"]],
        })
        result = self.post(self.alice, f"memories/{proposed['revision_id']}/confirm", {}, status=409)
        self.assertEqual(result["error"], "dependency_replaced_by_write")
        view = self.post(self.bob, "contexts", {"query": "migration"})
        self.assertEqual({item["revision_id"] for item in view["items"]},
                         {head["revision_id"], followup["revision_id"]})

    def test_delta_matches_full_retrieval_under_mixed_writes(self):
        generator = random.Random(742)
        rows = {}
        view = self.post(self.bob, "contexts", {"query": "migration", "budget_bytes": 800, "max_items": 2})
        for step in range(40):
            key = str(generator.randrange(8))
            owner, scope, last = rows.get(key, (self.alice, generator.choice(["private", "team"]), None))
            source = self.source(owner, scope)
            assertion = generator.choice(["nonmatching", "migration "+"x"*generator.randrange(400)])
            result = self.memory(owner, source, key, assertion, scope, expected_revision_id=last)
            rows[key] = owner, scope, result["revision_id"]
            if step % 9 == 0:
                self.post(owner, f"evidence/{source}/withdraw", {})
            delta = self.post(self.bob, f"contexts/{view['context_id']}/refresh",
                              {"generation": view["generation"]})
            view = apply_context_patch(view, delta)
            oracle = self.post(self.bob, "contexts", {"query": "migration", "budget_bytes": 800, "max_items": 2})
            self.assertEqual(view["items"], oracle["items"])

    def test_client_rejects_replayed_or_incomplete_patches(self):
        view = self.post(self.bob, "contexts", {"query": "migration"})
        self.memory(self.alice, self.source(self.alice), "release", "migration")
        delta = self.post(self.bob, f"contexts/{view['context_id']}/refresh", {"generation": 1})
        updated = apply_context_patch(view, delta)
        with self.assertRaisesRegex(ValueError, "Mismatched"):
            apply_context_patch(updated, delta)
        with self.assertRaisesRegex(ValueError, "Incomplete"):
            apply_context_patch(view, {**delta, "order": []})
        with self.assertRaisesRegex(ValueError, "same context generation"):
            apply_context_patch(view, {**delta, "generation": 1})

    def test_bilingual_selection_and_invalidation_use_the_same_tokens(self):
        evidence = self.source(self.alice)
        partial = self.memory(self.alice, evidence, "draft", "已完成数据库迁移前置核对")
        view = self.post(self.bob, "contexts", {"query": "PostgreSQL数据库迁移", "max_items": 1})
        self.assertEqual(view["items"][0]["revision_id"], partial["revision_id"])
        leader = self.memory(self.alice, evidence, "verified", "已通过ＰｏｓｔｇｒｅＳＱＬ数据库迁移验收")
        route = f"contexts/{view['context_id']}"
        delta = self.post(self.bob, route + "/refresh", {"generation": 1})
        view = apply_context_patch(view, delta)
        self.assertEqual([item["revision_id"] for item in view["items"]], [leader["revision_id"]])
        self.memory(self.alice, evidence, "future", "保存数据库配置")
        with patch.object(Store, "select", wraps=Store.select) as select:
            self.assertEqual(self.post(self.bob, route + "/validate", {"generation": 2})["status"], "valid")
            select.assert_not_called()

    def test_topk_cutoff_skips_later_candidates_and_rechecks_removal(self):
        evidence = self.source(self.alice)
        first = self.memory(self.alice, evidence, "a", "migration database")
        view = self.post(self.bob, "contexts", {"query": "migration database", "max_items": 1})
        route = f"contexts/{view['context_id']}"
        lower = self.memory(self.alice, self.source(self.alice), "z", "migration")
        with patch.object(Store, "select", wraps=Store.select) as select:
            result = self.post(self.bob, route + "/refresh", {"generation": 1})
            self.assertEqual(result["order"], [first["revision_id"]])
            select.assert_not_called()
        self.post(self.alice, f"evidence/{evidence}/withdraw", {})
        updated = self.post(self.bob, route + "/refresh", {"generation": 1})
        self.assertEqual(updated["order"], [lower["revision_id"]])

    def test_proposal_is_adopted_once_and_honors_evidence_scope(self):
        admin = self.store.member("project", "operator", "admin")
        source = self.source(self.alice)
        private = self.source(self.alice, "private")
        self.post(self.alice, "proposals", {"title": "Private", "evidence_id": private},
                  status=422)
        proposal = self.post(self.alice, "proposals", {"title": "Inspect report", "evidence_id": source})
        route = f"proposals/{proposal['proposal_id']}/adopt"
        self.post(self.bob, route, {}, status=403)
        task = self.post(admin, route, {}, operation="adopt")
        self.assertEqual(self.post(admin, route, {}), task)
        self.post(self.alice, f"evidence/{source}/restrict", {})
        self.post(self.bob, f"tasks/{task['id']}/read", {}, status=404)
        self.post(admin, route, {}, operation="adopt", status=404)

    def test_declared_tasks_gate_completion_in_transaction(self):
        prereq_id, prerequisite = self.task(self.alice, "Prepare input")
        task = self.post(self.bob, "tasks", {"title": "Consume input", "requires_tasks": [prereq_id]})
        route = f"tasks/{task['id']}"
        task = self.post(self.bob, route + "/claim", {"expected_generation": 1})
        body = {"expected_generation": task["generation"], "complete": True}
        self.assertEqual(self.post(self.bob, route + "/contribute", body, status=409)["error"],
                         "task_prerequisite_incomplete")
        self.post(self.alice, f"tasks/{prereq_id}/contribute", {
            "expected_generation": prerequisite["generation"], "complete": True,
        })
        self.assertEqual(self.post(self.bob, route + "/contribute", body)["task"]["state"], "done")

    def test_absence_guard_checks_visible_blockers_at_commit(self):
        task_id, task = self.task(self.alice, "Complete review")
        selector = {"label": "review-blocker"}
        delivery = {"expected_generation": task["generation"], "complete": True,
                    "no_unfinished_tasks_with_labels": [selector["label"]]}
        self.assertEqual(self.post(self.alice, "tasks/list", selector)["items"], [])
        blocker = self.post(self.bob, "tasks", {"title": "Resolve missing report",
                                               "labels": [selector["label"]]})
        self.assertEqual(self.post(self.alice, "tasks/list", selector)["items"][0]["id"], blocker["id"])
        self.assertEqual(self.post(self.alice, f"tasks/{task_id}/contribute", delivery, status=409),
                         {"error": "task_blockers_present"})
        self.assertEqual(self.post(self.alice, f"tasks/{task_id}/read", {})["generation"],
                         task["generation"])
        blocker_route = f"tasks/{blocker['id']}"
        active = self.post(self.bob, blocker_route + "/claim", {"expected_generation": 1})
        self.post(self.bob, blocker_route + "/contribute",
                  {"expected_generation": active["generation"], "complete": True})
        self.assertEqual(self.post(self.alice, f"tasks/{task_id}/contribute", delivery)["task"]["state"],
                         "done")

        admin = self.store.member("project", "operator", "admin")
        source = self.source(self.bob)
        proposal = self.post(self.bob, "proposals", {"title": "Private after review", "evidence_id": source})
        prerequisite = self.post(admin, f"proposals/{proposal['proposal_id']}/adopt", {})
        self.post(self.bob, "tasks", {"title": "Hidden blocker", "requires_tasks": [prerequisite["id"]],
                                     "labels": [selector["label"]]})
        self.post(self.bob, f"evidence/{source}/restrict", {})
        task_id, task = self.task(self.alice, "Complete release")
        self.assertEqual(self.post(self.alice, "tasks/list", selector)["items"], [])
        self.assertEqual(self.post(self.alice, f"tasks/{task_id}/contribute",
                                   {**delivery, "expected_generation": task["generation"]})["task"]["state"],
                         "done")
        self.post(self.bob, "tasks", {"title": "Review next release", "labels": [selector["label"]]})
        self.assertEqual(self.post(self.alice, f"tasks/{task_id}/read", {})["state"], "done")

    def test_compacted_event_history_forces_correct_reselection(self):
        view = self.post(self.bob, "contexts", {"query": "migration"})
        memory = self.memory(self.alice, self.source(self.alice), "release", "migration")
        with self.store.transaction(write=True) as db:
            self.assertGreater(journal.compact(db, "project", 0), 0)
            self.assertGreater(journal.watermark(db, "project"), 0)
        route = f"contexts/{view['context_id']}"
        refreshed = self.post(self.bob, route + "/refresh", {"generation": 1})
        self.assertEqual(refreshed["order"], [memory["revision_id"]])
        with patch.object(Store, "select", wraps=Store.select) as select:
            self.assertEqual(self.post(self.bob, route + "/validate", {"generation": 2})["status"],
                             "valid")
            select.assert_not_called()

    def test_validate_advances_only_the_equivalent_read_snapshot(self):
        view = self.post(self.bob, "contexts", {"query": "migration"})
        route = f"contexts/{view['context_id']}/validate"
        actor = {"workspace": "project", "principal": "alice", "role": "member"}
        source = self.source(self.alice)
        with self.store.transaction(write=True) as db:
            for number in range(130):
                self.store.publish(db, actor, {"scope": "team", "key": f"noise-{number}",
                                               "assertion": "gardening", "evidence_id": source})
            verified_sequence = journal.watermark(db, "project")
        payload = {"generation": 1}
        with patch.object(Store, "select", wraps=Store.select) as select:
            self.assertEqual(self.post(self.bob, route, payload)["status"], "valid")
            select.assert_called_once()
            select.reset_mock()
            self.assertEqual(self.post(self.bob, route, payload)["status"], "valid")
            select.assert_not_called()
        with self.store.transaction() as db:
            check = db.execute("SELECT c.generation,h.checked_through FROM contexts c "
                               "JOIN context_checks h ON h.context_id=c.id WHERE c.id=?",
                               (view["context_id"],)).fetchone()
        self.assertEqual(tuple(check), (1, verified_sequence))

        self.memory(self.alice, source, "more-noise", "gardening")
        persist = self.store.persist_validation

        def concurrent_publish(reader, ref, generation, sequence):
            self.memory(self.alice, source, "decision", "migration confirmed")
            persist(reader, ref, generation, sequence)

        with patch.object(self.store, "persist_validation", side_effect=concurrent_publish):
            self.assertEqual(self.post(self.bob, route, payload)["status"], "valid")
        self.assertEqual(self.post(self.bob, route, payload)["status"], "refresh_required")

    def test_evidence_event_uses_the_transitive_selected_ancestry(self):
        root_source = self.source(self.alice)
        root = self.memory(self.alice, root_source, "root", "verified input")
        middle = self.memory(self.alice, self.source(self.alice), "edge", "checked input",
                             depends_on=[root["revision_id"]])
        selected = self.memory(self.alice, self.source(self.alice), "migration", "migration ready",
                               depends_on=[middle["revision_id"]])
        independent = self.source(self.alice)
        self.memory(self.alice, independent, "inventory", "unrelated")
        bounded = self.post(self.bob, "contexts", {"query": "migration", "max_items": 1})
        unbounded = self.post(self.bob, "contexts", {"query": "migration"})
        self.assertEqual([item["revision_id"] for item in bounded["items"]], [selected["revision_id"]])
        self.post(self.alice, f"evidence/{independent}/withdraw", {})
        with patch.object(Store, "select", wraps=Store.select) as select:
            self.assertEqual(self.post(self.bob, f"contexts/{bounded['context_id']}/validate",
                                       {"generation": 1})["status"], "valid")
            select.assert_not_called()
            self.assertEqual(self.post(self.bob, f"contexts/{unbounded['context_id']}/validate",
                                       {"generation": 1})["status"], "valid")
            select.assert_called_once()
        self.post(self.alice, f"evidence/{root_source}/restrict", {})
        removed = self.post(self.bob, f"contexts/{bounded['context_id']}/refresh", {"generation": 1})
        self.assertEqual(removed["remove"], [selected["revision_id"]])
        self.post(self.bob, f"memories/{selected['memory_id']}/history", {}, status=404)

    def test_withdrawing_proposal_covers_task_and_contribution_memory(self):
        admin = self.store.member("project", "operator", "admin")
        binding = self.source(self.alice)
        proposal = self.post(self.alice, "proposals", {"title": "Prepare input", "evidence_id": binding})
        root = self.post(admin, f"proposals/{proposal['proposal_id']}/adopt", {})
        result = self.post(self.bob, "tasks", {"title": "Consume input", "requires_tasks": [root["id"]]})
        route = f"tasks/{result['id']}"
        self.post(self.bob, route + "/claim", {"expected_generation": 1})
        public = self.source(self.bob)
        self.post(self.bob, route + "/contribute", {
            "expected_generation": 2,
            "memories": [{"key": "release", "assertion": "migration", "evidence_id": public,
                          "scope": "team"}],
        })
        ctx = self.post(self.bob, "contexts", {"query": "migration"})
        self.assertEqual(len(ctx["items"]), 1)
        self.post(self.alice, f"evidence/{binding}/withdraw", {})
        self.post(self.bob, route + "/read", {}, status=404)
        refresh = self.post(self.bob, f"contexts/{ctx['context_id']}/refresh", {"generation": 1})
        self.assertEqual(refresh["remove"], [ctx["items"][0]["revision_id"]])

    def test_verification_receipt_survives_unrelated_write_but_not_policy_change(self):
        admin = self.store.member("project", "operator", "admin")
        policy = self.post(admin, "rules/verification", {"label": "release checks"})
        task_id, task = self.task(self.bob, "Publish artifact")
        route = f"tasks/{task_id}"
        delivery = {"expected_generation": task["generation"],
                    "artifacts": [self.artifact("delivery")]}
        self.post(self.bob, route + "/contribute", delivery, status=409)
        request = {"rule_version": policy["version"], "contribution": delivery}
        receipt = self.post(admin, route + "/verify", request)["verification_receipt"]
        self.task(self.alice, "Unrelated")
        self.post(self.bob, route + "/contribute",
                  {**delivery, "artifacts": [self.artifact("different")],
                   "verification_receipt": receipt}, status=409)
        first = self.post(self.bob, route + "/contribute",
                          {**delivery, "verification_receipt": receipt})

        delivery = {"expected_generation": first["task"]["generation"],
                    "artifacts": [self.artifact("another")]}
        receipt = self.post(admin, route + "/verify", {
            "rule_version": policy["version"], "contribution": delivery,
        })["verification_receipt"]
        self.post(admin, "rules/verification", {"label": "revised",
                  "expected_version": policy["version"]})
        self.post(self.bob, route + "/contribute",
                  {**delivery, "verification_receipt": receipt}, status=409)

    @unittest.skipUnless(hasattr(os, "O_NOFOLLOW"), "local artifact verifier requires Unix")
    def test_local_artifact_receipt_checks_bytes_before_publication(self):
        admin = self.store.member("project", "operator", "admin")
        rule = self.post(admin, "rules/verification", {"label": "Local content store"})
        task_id, task = self.task(self.alice, "Publish report")
        route = f"tasks/{task_id}"
        data = b"reproducible report\n"
        checksum = sha256(data).hexdigest()
        content = {"name": "report", "locator": f"urn:sha256:{checksum}", "sha256": checksum}
        proposal = {"expected_generation": task["generation"], "artifacts": [content], "complete": True}
        with tempfile.TemporaryDirectory() as directory:
            catalog = Path(directory)
            manifest = catalog / "contribution.json"
            manifest.write_text(encode(proposal))
            artifact = catalog / checksum
            def run(*flags, for_task=task_id):
                command = [sys.executable, "-m", "quotemem_team", "--data-dir", str(self.store.root),
                           "attest-local-artifacts", "project", "operator", for_task, rule["version"],
                           str(manifest), "--artifact-dir", str(catalog)]
                return subprocess.run([*command, *flags], capture_output=True, text=True, timeout=5)

            self.assertEqual(run().stderr.strip(), "artifact_unavailable")
            artifact.symlink_to(manifest)
            self.assertEqual(run().stderr.strip(), "artifact_unavailable")
            artifact.unlink()
            artifact.write_bytes(b"corrupt")
            self.assertEqual(run().stderr.strip(), "artifact_digest_mismatch")
            artifact.write_bytes(data)
            self.assertEqual(run("--max-bytes", "4").stderr.strip(), "artifact_verification_budget_exceeded")
            self.assertEqual(self.post(self.bob, route + "/artifacts", {})["items"], [])
            result = run()
            self.assertEqual(result.returncode, 0, result.stderr)
            receipt = json.loads(result.stdout)["verification_receipt"]
            self.post(self.alice, route + "/contribute", {
                **proposal, "verification_receipt": receipt, "complete": False,
            }, status=409)
            self.post(self.alice, route + "/contribute", {**proposal, "verification_receipt": receipt})
            remote = self.post(self.bob, route + "/artifacts", {})["items"]
            self.assertEqual(remote[0]["locator"], content["locator"])
            self.assertEqual((catalog / remote[0]["sha256"]).read_bytes(), data)

            next_id, next_task = self.task(self.bob, "Publish summary")
            summary = b"summary of the original report\n"
            summary_hash = sha256(summary).hexdigest()
            (catalog / summary_hash).write_bytes(summary)
            summary_request = {
                "expected_generation": next_task["generation"], "complete": True,
                "artifacts": [{"name": "summary", "locator": f"urn:sha256:{summary_hash}",
                               "sha256": summary_hash}],
                "requires_artifacts": [{"task_id": task_id, "name": "report",
                                        "revision_id": remote[0]["revision_id"]}],
            }
            manifest.write_text(encode(summary_request))
            artifact.unlink()
            self.assertEqual(run(for_task=next_id).stderr.strip(), "artifact_unavailable")
            artifact.write_bytes(data)
            result = run(for_task=next_id)
            self.assertEqual(result.returncode, 0, result.stderr)
            signed = {**summary_request, "verification_receipt": json.loads(result.stdout)["verification_receipt"]}
            self.post(admin, route + "/retire-artifact", {
                "name": "report", "expected_revision_id": remote[0]["revision_id"],
            })
            self.assertEqual(
                self.post(self.bob, f"tasks/{next_id}/contribute", signed, status=409)["error"],
                "artifact_dependency_changed",
            )

    def test_lesson_feedback_tracks_its_exact_version_and_scope(self):
        binding = self.source(self.alice)
        lesson = {"applicability": "during an isolated migration", "limitations": "no shared database"}
        first = self.memory(self.alice, binding, "lesson", "migration checklist", lesson=lesson)
        task_id, _ = self.task(self.bob, "Check staging")
        feedback = f"lessons/{first['revision_id']}/feedback"
        source = self.source(self.bob)
        self.post(self.bob, feedback,
                  {"task_id": task_id, "evidence_id": source, "outcome": "counterexample"})
        view = self.post(self.bob, "contexts", {"query": "migration"})
        self.assertEqual(view["items"][0]["lesson"], lesson)
        revised = {**lesson, "limitations": "single-writer staging only"}
        self.memory(self.alice, binding, "lesson", "migration revised", lesson=revised,
                    expected_revision_id=first["revision_id"])
        context = self.post(self.bob, f"contexts/{view['context_id']}/refresh", {"generation": 1})
        self.assertEqual(context["upsert"][0]["lesson"], revised)
        self.assertEqual(self.post(self.bob, feedback + "/read", {})["items"][0]["outcome"],
                         "counterexample")
        self.post(self.bob, f"evidence/{source}/restrict", {})
        self.assertEqual(self.post(self.bob, feedback + "/read", {})["items"], [])

    def test_empty_required_key_changes_only_when_team_value_arrives(self):
        view = self.post(self.bob, "contexts", {"query": "otherwise unrelated",
                                               "required_keys": ["needed"]})
        self.assertEqual(view["items"][0]["state"], "unavailable")
        route = f"contexts/{view['context_id']}"
        self.memory(self.alice, self.source(self.alice, "private"), "needed", "private value",
                    scope="private")
        self.assertEqual(self.post(self.bob, route + "/validate", {"generation": 1})["status"],
                         "valid")
        memory = self.memory(self.alice, self.source(self.alice), "needed", "public result")
        refreshed = self.post(self.bob, route + "/refresh", {"generation": 1})
        self.assertEqual(refreshed["remove"], [view["items"][0]["revision_id"]])
        self.assertEqual(refreshed["upsert"][0]["kind"], "required_memory")
        self.assertEqual(refreshed["order"], [memory["revision_id"]])

    def test_expired_lease_fences_old_worker_and_allows_takeover(self):
        task = self.post(self.alice, "tasks", {"title": "Leased task"})
        route = f"tasks/{task['id']}"
        with patch("quotemem_team.workspace.time.time", return_value=100):
            created = self.post(self.alice, route + "/claim", {"expected_generation": 1,
                                                              "lease_seconds": 2})
            self.assertEqual(created["lease_until"], 102)
            self.post(self.bob, route + "/claim", {"expected_generation": 2},
                      status=403)
        with patch("quotemem_team.workspace.time.time", return_value=101):
            renewed = self.post(self.alice, route + "/renew", {"expected_generation": 2,
                                                              "lease_seconds": 3})
            self.assertEqual(renewed["lease_until"], 104)
        with patch("quotemem_team.workspace.time.time", return_value=104):
            self.post(self.alice, route + "/contribute", {"expected_generation": 2,
                                                         "complete": True}, status=409)
            self.assertEqual(self.post(self.bob, route + "/claim",
                                       {"expected_generation": 2})["generation"], 3)
            self.post(self.alice, route + "/contribute", {"expected_generation": 2,
                                                         "complete": True}, status=409)
            self.assertEqual(self.post(self.bob, route + "/contribute", {
                "expected_generation": 3, "complete": True,
            })["task"]["state"], "done")

    def test_expired_context_returns_410_only_to_its_owner(self):
        with patch("quotemem_team.store.time.time", return_value=100):
            view = self.post(self.alice, "contexts", {"query": "migration", "ttl_seconds": 2})
        self.assertEqual(view["expires_at"], 102)
        route = f"contexts/{view['context_id']}/refresh"
        with patch("quotemem_team.store.time.time", return_value=102):
            self.post(self.bob, route, {"generation": 1}, status=404)
            self.post(self.alice, route, {"generation": 1}, status=410)
            with self.store.transaction(write=True) as db:
                self.assertEqual(Store.prune_contexts(db), 1)
            self.post(self.alice, route, {"generation": 1}, status=404)

    def restore_v4_evidence_events(self, db):
        db.execute("DROP TRIGGER journal_withdrawal")
        db.execute("DROP TRIGGER journal_evidence_restricted")
        db.execute("ALTER TABLE workspace_events DROP COLUMN evidence_id")
        apply_statements(db, journal.SCHEMA)

    def restore_v8_positions(self, db):
        for table in ("withdrawal_receipt_jobs", "withdrawal_segments", "withdrawal_receipts"):
            db.execute(f"DROP TABLE {table}")
        db.execute("DROP TRIGGER journal_memory_index_coverage")
        db.execute("DROP TABLE memory_index_coverage")
        db.execute("DROP TRIGGER withdraw_narrowed_copies")
        db.execute("DROP TABLE room_evidence_spans")
        db.execute("DROP TABLE sharing_candidates")
        db.execute("DROP TABLE room_intakes")
        for table in ("context_room_filters", "memory_postings", "position_heads", "position_versions", "actor_credentials"):
            db.execute(f"DROP TABLE {table}")

    def restore_v6_sharing(self, db):
        self.restore_v8_positions(db)
        db.execute("DROP TABLE context_deliveries")
        db.execute("ALTER TABLE contexts DROP COLUMN shared_only")
        db.execute("DROP TRIGGER confirmed_current_version")
        db.execute("DROP TRIGGER withdraw_copied_evidence")
        db.execute("DROP INDEX copied_evidence_source")
        db.execute("DROP TRIGGER journal_memory")
        for field in ("proposed_from", "proposed_epoch", "kind", "state"):
            db.execute(f"ALTER TABLE versions DROP COLUMN {field}")
        db.execute("ALTER TABLE memories DROP COLUMN head_epoch")
        apply_statements(db, journal.SCHEMA)
        db.execute("ALTER TABLE evidence DROP COLUMN evidence_mode")
        db.execute("ALTER TABLE evidence DROP COLUMN source_evidence_id")

    def restore_v5_rooms(self, db):
        self.restore_v6_sharing(db)
        for name in ("journal_role_changed", "journal_room_grant", "journal_room_revoke", "journal_room_role_changed"):
            db.execute(f"DROP TRIGGER {name}")
        db.execute("CREATE TABLE context_roles(id TEXT PRIMARY KEY REFERENCES contexts(id) ON DELETE CASCADE,role TEXT NOT NULL)")
        db.execute("INSERT INTO context_roles SELECT id,role FROM context_audience")
        for name in ("context_audience", "audience_versions", "room_members", "rooms"):
            db.execute(f"DROP TABLE {name}")
        db.execute("DELETE FROM workspace_events WHERE kind IN ('room_created','audience_changed')")

    def test_evidence_event_migration_restores_the_schema_after_failure(self):
        with self.store.transaction(write=True) as db:
            self.restore_v5_rooms(db)
            self.restore_v4_evidence_events(db)
            db.execute("PRAGMA user_version=4")
        with patch("quotemem_team.migrations.MIGRATIONS", {5: journal.EVIDENCE_EVENT_MIGRATION + "INVALID;\n"}):
            with self.assertRaises(sqlite3.OperationalError):
                Store(self.store.root).close()
        with self.store.transaction() as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 4)
            self.assertNotIn("evidence_id", {row[1] for row in db.execute("PRAGMA table_info(workspace_events)")})
            trigger = db.execute("SELECT sql FROM sqlite_master WHERE name='journal_withdrawal'").fetchone()[0]
            self.assertNotIn("evidence_id", trigger)
        Store(self.store.root).close()

    def test_room_migration_rolls_back_audience_rename_and_preserves_existing_members(self):
        with self.store.transaction(write=True) as db:
            self.restore_v5_rooms(db)
            db.execute("PRAGMA user_version=5")
        with patch("quotemem_team.migrations.MIGRATIONS", {6: rooms.MIGRATION + "INVALID;\n"}):
            with self.assertRaises(sqlite3.OperationalError):
                Store(self.store.root).close()
        with self.store.transaction() as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 5)
            db.execute("SELECT role FROM context_roles")
            self.assertIsNone(db.execute("SELECT 1 FROM sqlite_master WHERE name='rooms'").fetchone())
        Store(self.store.root).close()
        self.assertEqual(self.post(self.alice, "rooms/list", {})["items"], [
            {"room_id": "team", "name": "team", "kind": "team", "role": "maintainer"},
        ])
        self.assertEqual(self.post(self.bob, "rooms/list", {})["items"][0]["role"], "member")

    def test_sharing_migration_rolls_back_the_pointer_event_schema(self):
        evidence = self.source(self.alice)
        legacy = self.memory(self.alice, evidence, "legacy", "migration ready")
        view = self.post(self.bob, "contexts", {"query": "migration"})
        with self.store.transaction(write=True) as db:
            self.restore_v6_sharing(db)
            db.execute("PRAGMA user_version=6")
        with patch("quotemem_team.migrations.MIGRATIONS", {7: sharing.MIGRATION + "INVALID;\n"}):
            with self.assertRaises(sqlite3.OperationalError):
                Store(self.store.root).close()
        with self.store.transaction() as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 6)
            self.assertNotIn("state", {row[1] for row in db.execute("PRAGMA table_info(versions)")})
            self.assertEqual(db.execute("SELECT next_revision FROM memory_event_heads").fetchone()[0],
                             legacy["revision_id"])
        Store(self.store.root).close()
        self.post(self.bob, f"contexts/{view['context_id']}/refresh", {"generation": 1}, status=410)
        rebuilt = self.post(self.bob, "contexts", {"query": "migration"})
        self.assertEqual(rebuilt["items"][0]["revision_id"], legacy["revision_id"])

    def test_delivery_migration_rolls_back_and_keeps_legacy_contexts(self):
        version = self.memory(self.alice, self.source(self.alice), "migration", "migration approved")
        view = self.post(self.bob, "contexts", {"query": "migration"})
        with self.store.transaction(write=True) as db:
            self.restore_v8_positions(db)
            db.execute("DROP TABLE context_deliveries")
            db.execute("ALTER TABLE contexts DROP COLUMN shared_only")
            db.execute("PRAGMA user_version=7")
        with patch("quotemem_team.migrations.MIGRATIONS", {8: delivery.MIGRATION + "INVALID;\n"}):
            with self.assertRaises(sqlite3.OperationalError):
                Store(self.store.root).close()
        with self.store.transaction() as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 7)
            self.assertIsNone(db.execute("SELECT 1 FROM sqlite_master WHERE name='context_deliveries'").fetchone())
        Store(self.store.root).close()
        route = f"contexts/{view['context_id']}/refresh"
        self.assertEqual(self.post(self.bob, route, {"generation": 1})["order"], [version["revision_id"]])

    def test_schema_bootstrap_is_versioned_and_preserves_legacy_workspace(self):
        evidence = self.source(self.alice)
        memory = self.memory(self.alice, evidence, "legacy", "migration")
        with closing(sqlite3.connect(self.store.path)) as db, db:
            self.restore_v5_rooms(db)
            self.restore_v4_evidence_events(db)
            db.execute("PRAGMA user_version=0")
            db.execute("PRAGMA application_id=0")
        Store(self.store.root).close()
        with closing(sqlite3.connect(self.store.path)) as db, db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], SCHEMA_VERSION)
        selected = self.post(self.bob, "contexts", {"query": "migration"})
        self.assertEqual(selected["items"][0]["revision_id"], memory["revision_id"])
        with closing(sqlite3.connect(self.store.path)) as db, db:
            db.execute("PRAGMA user_version=99")
        with self.assertRaisesRegex(RuntimeError, "newer"):
            Store(self.store.root).close()

    def test_context_without_audience_proof_must_be_rebuilt(self):
        view = self.post(self.alice, "contexts", {"query": "migration"})
        with closing(sqlite3.connect(self.store.path)) as db, db:
            self.restore_v5_rooms(db)
            self.restore_v4_evidence_events(db)
            db.execute("DROP TABLE context_roles")
            db.execute("PRAGMA user_version=1")
        Store(self.store.root).close()
        route = f"contexts/{view['context_id']}/refresh"
        self.assertEqual(self.post(self.alice, route, {"generation": 1}, status=410),
                         {"error": "context_audience_changed"})
        self.assertEqual(self.post(self.alice, "contexts", {"query": "migration"})["items"], [])

    def test_ranking_migration_invalidates_old_cutoff_proofs(self):
        evidence = self.source(self.alice)
        memory = self.memory(self.alice, evidence, "review", "已完成数据库迁移")
        # A v3 view saw this continuous sentence as a different token.
        with patch.object(Store, "select", return_value=[]):
            view = self.post(self.bob, "contexts", {"query": "数据库迁移", "max_items": 1})
        with closing(sqlite3.connect(self.store.path)) as db, db:
            self.restore_v5_rooms(db)
            self.restore_v4_evidence_events(db)
            db.execute("PRAGMA user_version=3")
        Store(self.store.root).close()
        route = f"contexts/{view['context_id']}/refresh"
        self.post(self.bob, route, {"generation": 1}, status=410)
        rebuilt = self.post(self.bob, "contexts", {"query": "数据库迁移", "max_items": 1})
        self.assertEqual([item["revision_id"] for item in rebuilt["items"]], [memory["revision_id"]])

    def test_store_wont_initialize_an_unrelated_database(self):
        root = self.store.root.parent / "unrelated"
        root.mkdir()
        other = root / "memory.db"
        with closing(sqlite3.connect(other)) as db, db:
            db.execute("CREATE TABLE provider_data(content TEXT)")
        with self.assertRaisesRegex(RuntimeError, "Not a recognized Team HeavenBase workspace"):
            Store(root)
        with closing(sqlite3.connect(other)) as db, db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 0)
            self.assertEqual(db.execute("PRAGMA journal_mode").fetchone()[0], "delete")

    def test_wire_budget(self):
        self.memory(self.alice, self.source(self.alice), "migration", "migration 数据")
        item_list = self.post(self.bob, "contexts", {"query": "migration"})["items"]
        size = len(encode(item_list).encode())
        self.assertEqual(self.post(self.bob, "contexts", {
            "query": "migration", "budget_bytes": size,
        })["items"], item_list)
        self.assertEqual(self.post(self.bob, "contexts", {
            "query": "migration", "budget_bytes": size - 1,
        })["items"], [])


class QuoteMemTest(unittest.TestCase):
    def test_provenance_contract(self):
        requests = []

        class Upstream(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                requests.append((self.path, payload))
                data = {"memory_id": "m1", "revision_id": "r1", "redacted": False, "quotes": [
                    {"evidence_id": "e1", "byte_start": 3, "byte_end": 9, "quote": "上海"}
                ]}
                self.send_response(200)
                self.end_headers()
                self.wfile.write(encode({"schema_version": 2, "data": data}).encode())

        with ThreadingHTTPServer(("127.0.0.1", 0), Upstream) as server:
            thread = threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True)
            thread.start()
            try:
                url = f"http://127.0.0.1:{server.server_port}"
                with patch.dict(os.environ, {"QUOTEMEM_TOKEN": "test-token"}):
                    self.assertEqual(read_quote(url, "u1", "m1", "r1", 0),
                                     {"quote": "上海", "source": "quotemem:m1:r1:e1:3-9"})
                    with self.assertRaises(Problem):
                        read_quote(url, "u1", "m1", "wrong", 0)
            finally:
                server.shutdown()
                thread.join()
        path, body = requests[0]
        self.assertEqual(path, "/memory/provenance")
        self.assertEqual(body["target"]["revision_id"], "r1")


if __name__ == "__main__":
    unittest.main()
