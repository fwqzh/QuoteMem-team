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

from quotemem_team import journal, legacy_rooms, rooms
from quotemem_team.__main__ import handler
from quotemem_team.client import apply_context_patch
from quotemem_team.migrations import SCHEMA_VERSION
from quotemem_team.quotemem import read_quote
from quotemem_team.store import Problem, Store, encode


class WorkspaceTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.store = Store(temporary.name + "/team.sqlite3")
        self.alice = self.store.member("project", "alice", "member")
        self.bob = self.store.member("project", "bob", "member")
        self.set_team_role(self.bob, "member")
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
                                               "scope": scope})["evidence_id"]

    def memory(self, actor, source, key, assertion, scope="team", **fields):
        body = {"key": key, "assertion": assertion, "evidence_id": source, "scope": scope, **fields}
        if scope == "private":
            return self.post(actor, "memories", body)
        return self.legacy_memory(actor, body)

    def legacy_memory(self, token, body):
        # Use the domain writer that existing task contributions still use.
        with self.store.transaction(write=True) as db:
            actor = self.store.authenticate(db, "project", f"Bearer {token}")
            result = self.store.publish(db, actor, body)
            if body["scope"] == "team":
                legacy_rooms.project_team_write(db, actor, result["revision_id"])
            return result

    def set_team_role(self, token, role):
        with self.store.transaction(write=True) as db:
            caller = self.store.authenticate(db, "project", f"Bearer {self.alice}")
            member = self.store.authenticate(db, "project", f"Bearer {token}")
            room = next(item["room_id"] for item in rooms.list_rooms(db, caller)["items"]
                        if item["name"] == "team" and item["kind"] == "team")
            return rooms.set_room_member(db, caller, room, member["principal"], role)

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

    def test_device_credentials_coexist_and_revoke_independently(self):
        admin = self.store.member("project", "operator", "admin")
        other_admin = self.store.member("other", "operator", "admin")
        body = {"principal": "alice", "label": "desktop"}
        self.post(self.bob, "credentials", body, status=403)
        desktop = self.post(admin, "credentials", body)
        laptop = self.post(admin, "credentials", {**body, "label": "laptop"})
        for token in (self.alice, desktop["token"], laptop["token"]):
            self.assertEqual(self.post(token, "identity", {})["principal"], "alice")
        view = self.post(laptop["token"], "contexts", {"query": "migration"})
        revoke = {"credential_id": laptop["credential_id"]}
        self.post(other_admin, "credentials/revoke", revoke, workspace="other", status=404)
        self.assertTrue(self.post(admin, "credentials/revoke", revoke)["revoked"])
        self.post(laptop["token"], "identity", {}, status=401)
        self.assertEqual(self.post(desktop["token"], f"contexts/{view['context_id']}/validate",
                                   {"generation": 1})["status"], "valid")
        with self.store.transaction() as db:
            stored = db.execute("SELECT token_hash FROM credentials WHERE id=?",
                                (desktop["credential_id"],)).fetchone()[0]
        self.assertEqual(stored, sha256(desktop["token"].encode()).hexdigest())

    def test_rooms_require_explicit_membership_and_maintainer_grants(self):
        self.set_team_role(self.bob, "remove")
        team = self.post(self.alice, "rooms/list", {})["items"]
        self.assertEqual([(room["name"], room["role"]) for room in team], [("team", "maintainer")])
        self.assertEqual(self.post(self.bob, "rooms/list", {})["items"], [])
        self.post(self.bob, "rooms", {"name": "Unauthorized"}, status=403)
        room = self.post(self.alice, "rooms", {"name": "Partner", "kind": "external"})
        self.assertEqual(room["kind"], "external")
        command = [sys.executable, "-m", "quotemem_team", "--db", self.store.path, "room-member", "project"]
        invisible = subprocess.run(command + ["bob", room["room_id"], "bob", "member"],
                                   capture_output=True, text=True, timeout=10)
        self.assertEqual(invisible.stderr.strip(), "not_found")
        removed_maintainer = subprocess.run(command + ["alice", room["room_id"], "alice", "remove"],
                                            capture_output=True, text=True, timeout=10)
        self.assertEqual(removed_maintainer.stderr.strip(), "last_room_maintainer")
        subprocess.run(command + ["alice", room["room_id"], "bob", "member"],
                       check=True, capture_output=True, text=True, timeout=10)
        visible = self.post(self.bob, "rooms/list", {})["items"]
        self.assertEqual([(row["room_id"], row["role"]) for row in visible], [(room["room_id"], "member")])
        denied = subprocess.run(command + ["bob", room["room_id"], "bob", "maintainer"],
                                capture_output=True, text=True, timeout=10)
        self.assertEqual(denied.stderr.strip(), "room_maintenance_denied")
        subprocess.run(command + ["alice", room["room_id"], "bob", "remove"],
                       check=True, capture_output=True, text=True, timeout=10)
        self.assertEqual(self.post(self.bob, "rooms/list", {})["items"], [])

    def test_room_migration_enrolls_existing_members_in_team(self):
        admin = self.store.member("project", "operator", "admin")
        with closing(sqlite3.connect(self.store.path)) as db, db:
            self.drop_room_schema(db)
            db.execute("PRAGMA user_version=5")
        Store(self.store.path)
        member_room = self.post(self.bob, "rooms/list", {})["items"]
        admin_room = self.post(admin, "rooms/list", {})["items"]
        self.assertEqual([(row["name"], row["role"]) for row in member_room], [("team", "member")])
        self.assertEqual([(row["name"], row["role"]) for row in admin_room], [("team", "maintainer")])
        self.assertEqual(member_room[0]["room_id"], admin_room[0]["room_id"])

    def test_room_publication_snapshot_visibility_and_cascade(self):
        outsider = self.store.member("project", "carol", "admin")
        alice = {"workspace": "project", "principal": "alice", "role": "member"}
        team = self.post(self.alice, "rooms/list", {})["items"][0]["room_id"]
        partner = self.post(self.alice, "rooms", {"name": "Partner", "kind": "external"})["room_id"]
        with self.store.transaction(write=True) as db:
            rooms.set_room_member(db, alice, team, "bob", "member")
            rooms.set_room_member(db, alice, partner, "bob", "member")
        proof = self.post(self.alice, "evidence", {
            "source": "test:approved", "quote": "migration approved; confidential note",
        })["evidence_id"]
        private = self.memory(self.alice, proof, "migration", "migration approved", scope="private")
        publication = self.post(self.alice, "publications", {
            "room_id": team, "key": "migration", "kind": "decision",
            "source_revision_id": private["revision_id"],
        }, operation="share")
        pid, ref = publication["publication_id"], publication["version_id"]
        self.assertEqual(publication["state"], "proposed")
        self.assertEqual(publication["evidence_mode"], "reference")
        self.assertNotIn("quote", publication)
        self.post(self.bob, f"publications/{pid}/history", {}, status=404)
        self.post(self.bob, f"publications/{ref}/read", {}, status=404)
        self.assertEqual(self.post(self.bob, "contexts", {"query": "migration"})["items"], [])
        self.post(self.alice, f"publications/versions/{ref}/confirm", {})
        current = self.post(self.bob, f"publications/{pid}/read", {})
        self.assertEqual(current["source"], "test:approved")
        self.assertNotIn("quote", current)
        self.assertNotIn("private_diverged", current)
        self.assertFalse(self.post(self.alice, f"publications/{pid}/read", {})["private_diverged"])
        self.post(self.bob, f"evidence/{proof}/read", {}, status=404)
        self.post(self.bob, f"memories/{private['memory_id']}/history", {}, status=404)
        self.post(outsider, f"publications/{pid}/read", {}, status=404)
        self.post(outsider, f"publications/{pid}/history", {}, status=404)
        self.assertEqual(self.post(outsider, "contexts", {"query": "migration"})["items"], [])
        resale = self.post(self.bob, "publications", {
            "room_id": partner, "key": "migration", "assertion": "migration approved",
            "source_publication_version_id": ref,
        }, status=403)
        self.assertEqual(resale, {"error": "resale_denied"})

        revised = self.memory(self.alice, proof, "migration", "migration paused", scope="private",
                              expected_revision_id=private["revision_id"])
        self.assertEqual(self.post(self.bob, f"publications/{pid}/read", {})["assertion"], "migration approved")
        self.assertNotIn("private_diverged", self.post(self.bob, f"publications/{pid}/history", {})["items"][0])
        self.assertTrue(self.post(self.alice, f"publications/{pid}/read", {})["private_diverged"])
        self.assertTrue(self.post(self.alice, f"publications/{pid}/history", {})["items"][0]["private_diverged"])
        attestation = self.post(self.bob, "publications", {
            "room_id": team, "key": "follow-up", "assertion": "migration ready for review",
            "evidence_mode": "attestation", "depends_on": [ref],
        })
        attestation_id = attestation["version_id"]
        self.post(self.bob, f"publications/{attestation_id}/confirm", {})
        item = self.post(self.alice, f"publications/{attestation_id}/read", {})
        self.assertFalse({"quote", "source", "evidence_ref"} & item.keys())

        view = self.post(self.bob, "contexts", {"query": "migration"})
        route = f"contexts/{view['context_id']}/refresh"
        self.assertEqual({item["revision_id"] for item in view["items"]}, {ref, attestation_id})
        with self.store.transaction(write=True) as db:
            rooms.set_room_member(db, alice, team, "bob", "remove")
        removal = self.post(self.bob, route, {"generation": 1})
        self.assertEqual(set(removal["remove"]), {ref, attestation_id})
        self.post(self.bob, f"publications/{pid}/history", {}, status=404)
        with self.store.transaction(write=True) as db:
            rooms.set_room_member(db, alice, team, "bob", "member")
        view = self.post(self.bob, "contexts", {"query": "migration"})
        self.post(self.alice, f"publications/{ref}/withdraw", {})
        delta = self.post(self.bob, f"contexts/{view['context_id']}/refresh", {"generation": 1})
        self.assertEqual(set(delta["remove"]), {ref, attestation_id})
        self.assertEqual([item["revision_id"] for item in self.post(self.alice, "contexts", {
            "query": "migration",
        })["items"]], [revised["revision_id"]])

    def test_quote_publication_only_exposes_explicit_excerpt(self):
        alice = {"workspace": "project", "principal": "alice", "role": "member"}
        room = self.post(self.alice, "rooms/list", {})["items"][0]["room_id"]
        with self.store.transaction(write=True) as db:
            rooms.set_room_member(db, alice, room, "bob", "member")
        source = self.post(self.alice, "evidence", {
            "quote": "Release approved. Private rationale.", "source": "memo:4",
        })
        body = {"room_id": room, "key": "approval", "assertion": "release approval",
                "evidence_mode": "quote", "evidence_ref": source["evidence_id"]}
        self.post(self.alice, "publications", {**body, "excerpt": "Invented quote"}, status=422)
        published = self.post(self.alice, "publications", {**body, "excerpt": "Release approved."})
        self.post(self.alice, f"publications/{published['version_id']}/confirm", {})
        view = self.post(self.bob, "contexts", {"query": "release"})
        self.assertEqual(view["items"][0]["quote"], "Release approved.")
        self.assertNotIn("Private rationale", encode(view))
        with self.store.transaction() as db:
            stored = db.execute("SELECT quote FROM publication_versions WHERE id=?",
                                (published["version_id"],)).fetchone()[0]
        self.assertEqual(stored, "Release approved.")

    def test_evidence_withdrawal_skips_independent_cutoffs_and_retires_room_lineage(self):
        room = self.post(self.alice, "rooms/list", {})["items"][0]["room_id"]
        outsider = self.store.member("project", "outside", "admin")

        def publish(key, assertion, *, proof=None, parents=()):
            body = {"room_id": room, "key": key, "assertion": assertion, "depends_on": list(parents)}
            body.update({"evidence_ref": proof} if proof else {"evidence_mode": "attestation"})
            result = self.post(self.alice, "publications", body)
            self.post(self.alice, f"publications/versions/{result['version_id']}/confirm", {})
            return result

        independent = self.source(self.alice, "private")
        publish("noise", "billing", proof=independent)
        used = self.source(self.alice, "private")
        root = publish("source", "background reference", proof=used)
        child = publish("delivery", "migration", parents=[root["version_id"]])
        context = self.post(self.bob, "contexts", {"query": "migration", "max_items": 1})
        self.assertEqual([item["version_id"] for item in context["items"]], [child["version_id"]])
        unbounded = self.post(self.bob, "contexts", {"query": "migration"})
        outside = self.post(outsider, "contexts", {"query": "migration"})

        self.post(self.alice, f"evidence/{independent}/withdraw", {})
        with patch.object(Store, "select", wraps=Store.select) as select:
            self.assertEqual(self.post(self.bob, f"contexts/{context['context_id']}/validate",
                                       {"generation": 1})["status"], "valid")
            self.assertEqual(self.post(outsider, f"contexts/{outside['context_id']}/validate",
                                       {"generation": 1})["status"], "valid")
            select.assert_not_called()
            self.post(self.bob, f"contexts/{unbounded['context_id']}/validate", {"generation": 1})
            select.assert_called_once()

        self.post(self.alice, f"evidence/{used}/withdraw", {})
        with self.store.transaction() as db:
            heads = db.execute("SELECT current_version_id FROM publications WHERE id IN (?,?)",
                               (root["publication_id"], child["publication_id"])).fetchall()
            self.assertEqual([row[0] for row in heads], [None, None])
            proof = db.execute("SELECT evidence_id FROM evidence_event_sources ORDER BY seq DESC").fetchone()[0]
            self.assertEqual(proof, used)
        delta = self.post(self.bob, f"contexts/{context['context_id']}/refresh", {"generation": 1})
        self.assertEqual(delta["remove"], [child["version_id"]])
        self.post(self.bob, f"publications/{child['publication_id']}/history", {}, status=404)

    def test_confirmation_rejects_stale_replacement_and_withdrawal_does_not_revive(self):
        room = self.post(self.alice, "rooms/list", {})["items"][0]["room_id"]
        body = {"room_id": room, "key": "decision", "kind": "decision", "evidence_mode": "attestation"}
        initial = self.post(self.bob, "publications", {**body, "assertion": "initial decision"})
        self.post(self.alice, f"publications/{initial['version_id']}/read", {}, status=404)
        self.post(self.alice, f"publications/versions/{initial['version_id']}/confirm", {})
        replace = {**body, "expected_version_id": initial["version_id"]}
        first = self.post(self.bob, "publications", {**replace, "assertion": "newer decision"})
        second = self.post(self.bob, "publications", {**replace, "assertion": "competing decision"})
        path = f"publications/{initial['publication_id']}/read"
        self.assertEqual(self.post(self.alice, path, {})["version_id"], initial["version_id"])
        self.post(self.bob, f"publications/{first['version_id']}/confirm", {})
        outcome = self.post(self.bob, f"publications/{second['version_id']}/confirm", {}, status=409)
        self.assertEqual(outcome["error"], "publication_version_conflict")
        self.post(self.alice, f"publications/{first['publication_id']}/withdraw", {})
        self.post(self.alice, path, {}, status=404)

    def test_private_evidence_event_reaches_derived_snapshot_in_another_room(self):
        main = self.post(self.alice, "rooms/list", {})["items"][0]["room_id"]
        partner = self.post(self.alice, "rooms", {"name": "Partner", "kind": "external"})["room_id"]
        self.set_team_role(self.bob, "remove")
        with self.store.transaction(write=True) as db:
            actor = self.store.authenticate(db, "project", f"Bearer {self.alice}")
            rooms.set_room_member(db, actor, partner, "bob", "member")
        proof = self.source(self.alice, "private")
        source = self.post(self.alice, "publications", {
            "room_id": main, "key": "root", "assertion": "approved", "evidence_ref": proof,
        })
        self.post(self.alice, f"publications/{source['version_id']}/confirm", {})
        child = self.post(self.alice, "publications", {
            "room_id": partner, "key": "release", "assertion": "migration",
            "source_publication_version_id": source["version_id"], "evidence_mode": "attestation",
        })
        self.post(self.alice, f"publications/{child['version_id']}/confirm", {})
        self.post(self.bob, f"publications/{source['publication_id']}/read", {}, status=404)
        initial = self.post(self.bob, "contexts", {"query": "migration", "max_items": 1})
        self.assertEqual([item["version_id"] for item in initial["items"]], [child["version_id"]])
        self.post(self.alice, f"evidence/{proof}/withdraw", {})
        self.assertEqual(self.post(self.bob, f"contexts/{initial['context_id']}/refresh",
                                   {"generation": 1})["remove"], [child["version_id"]])

    def test_reference_publication_can_keep_original_off_the_workspace_server(self):
        room = self.post(self.alice, "rooms/list", {})["items"][0]["room_id"]
        result = self.post(self.alice, "publications", {
            "room_id": room, "key": "approval", "assertion": "release approved",
            "source": "private-book:review-4",
        })
        self.assertEqual((result["evidence_mode"], result["source"]), ("reference", "private-book:review-4"))
        with self.store.transaction() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM evidence").fetchone()[0], 0)
            snapshot = db.execute("SELECT evidence_ref,quote FROM publication_versions WHERE id=?",
                                  (result["version_id"],)).fetchone()
            self.assertEqual(tuple(snapshot), (None, None))

    def test_provenance_kind_comes_from_import_metadata(self):
        evidence = self.post(self.alice, "evidence", {
            "source": "quotemem:claimed-revision", "quote": "registered by a client", "scope": "team",
        })
        self.post(self.bob, f"evidence/{evidence['evidence_id']}/read", {}, status=404)
        read = self.post(self.alice, f"evidence/{evidence['evidence_id']}/read", {})
        self.assertEqual(read["provenance"], {"kind": "declared", "status": "declared"})

    def test_role_scoped_reads_and_replay_follow_current_membership(self):
        author = self.store.member("project", "alice", "reviewer")
        reviewer = self.store.member("project", "carol", "reviewer")
        admin = self.store.member("project", "operator", "admin")
        self.alice = author
        self.set_team_role(reviewer, "member")
        selector = {"query": "migration"}
        unaffected = self.post(self.bob, "contexts", selector)
        source_body = {"scope": "role:reviewer", "source": "review:1", "quote": "review details"}
        source = self.post(author, "evidence", source_body, operation="review-evidence")
        memory_body = {**source, "scope": "role:reviewer", "key": "migration-gate",
                       "assertion": "migration needs review",
                       "lesson": {"applicability": "staging only"}}
        memory = self.legacy_memory(author, memory_body)
        evidence_route = f"evidence/{source['evidence_id']}/read"
        history = f"memories/{memory['memory_id']}/history"
        self.post(reviewer, evidence_route, {}, status=404)
        self.post(reviewer, history, {}, status=404)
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
        self.assertEqual(view["items"], [])
        ordinary = self.store.member("project", "alice", "member")
        self.post(author, "identity", {}, status=401)
        route = f"contexts/{view['context_id']}/refresh"
        self.assertEqual(self.post(ordinary, route, {"generation": 1}, status=410),
                         {"error": "context_role_changed"})
        self.assertEqual(self.post(ordinary, "contexts", selector)["items"], [])
        self.assertEqual(self.post(ordinary, evidence_route, {})["quote"], "review details")
        self.post(ordinary, history, {}, status=404)
        self.assertEqual(self.post(ordinary, "evidence", source_body, operation="review-evidence"), source)
        self.post(ordinary, "memories", memory_body, operation="review-memory", status=422)
        self.post(ordinary, feedback_route, feedback, operation="review-feedback", status=404)
        self.post(ordinary, f"tasks/{task_id}/contribute", delivery, operation="review-contribution", status=404)
        self.assertEqual(self.post(ordinary, f"tasks/{task_id}/read", {})["state"], "done")

        peer_view = self.post(reviewer, "contexts", selector)
        self.post(admin, f"evidence/{source['evidence_id']}/restrict", {}, status=404)
        restored = self.store.member("project", "alice", "reviewer")
        self.post(restored, f"evidence/{source['evidence_id']}/restrict", {})
        peer_delta = self.post(reviewer, f"contexts/{peer_view['context_id']}/refresh", {"generation": 1})
        self.assertEqual(peer_delta["order"], [])
        self.assertEqual(peer_delta["remove"], [])
        self.post(reviewer, history, {}, status=404)

    def test_read_snapshot_cannot_mix_old_room_membership_with_new_content(self):
        source = self.source(self.alice)
        first = self.memory(self.alice, source, "release", "migration first")
        with self.store.transaction() as db:
            pinned = self.store.authenticate(db, "project", f"Bearer {self.bob}")
            self.set_team_role(self.bob, "remove")
            current = self.memory(self.alice, source, "release", "migration second",
                                  expected_revision_id=first["revision_id"])
            old_snapshot = self.store.select(db, pinned, "migration", 4096)
            self.assertEqual([item["revision_id"] for item in old_snapshot], [first["revision_id"]])

        self.assertEqual(self.post(self.bob, "contexts", {"query": "migration"})["items"], [])
        self.post(self.bob, f"memories/{first['memory_id']}/history", {}, status=404)
        self.set_team_role(self.bob, "member")
        newer = self.post(self.bob, "contexts", {"query": "migration"})
        self.assertEqual([item["revision_id"] for item in newer["items"]], [current["revision_id"]])

    def test_new_candidate_refresh_and_private_data(self):
        visible = self.source(self.alice)
        self.memory(self.alice, visible, "db", "migration")
        view = self.post(self.bob, "contexts", {"query": "migration SQL", "budget_bytes": 2048})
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
                  "depends_on": [private["revision_id"]]}, status=422)
        ctx = self.post(self.bob, "contexts", {"query": "migration"})
        self.assertEqual(len(ctx["items"]), 4)
        self.post(self.alice, f"evidence/{root_evidence}/withdraw", {})
        patch_result = self.post(self.bob, f"contexts/{ctx['context_id']}/refresh", {"generation": 1})
        self.assertEqual(len(patch_result["remove"]), 3)
        self.assertEqual(len(patch_result["order"]), 1)

    @unittest.skipIf(sys.platform == "win32", "pipe readiness requires a Unix host")
    def test_committed_write_replays_after_writer_process_exits_before_reply(self):
        source = self.source(self.alice, "private")
        body = {"key": "cutover", "evidence_id": source, "assertion": "migration"}
        with self.store.transaction() as db:
            previous = journal.watermark(db, "project")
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
        with subprocess.Popen([sys.executable, "-c", script, self.store.path],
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
        with self.store.transaction() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM versions").fetchone()[0], 1)
            self.assertEqual(journal.watermark(db, "project"), previous + 1)
        view = self.post(self.alice, "contexts", {"query": "migration"})
        self.assertEqual(view["items"][0]["revision_id"], result["revision_id"])

    def test_compare_and_swap_and_idempotency(self):
        evidence = self.source(self.alice, "private")
        body = {"key": "release", "assertion": "migration", "evidence_id": evidence}
        original = self.post(self.alice, "memories", body, operation="publish-one")
        self.assertEqual(self.post(self.alice, "memories", body, operation="publish-one"), original)
        self.post(self.alice, "memories", {**body, "assertion": "changed"},
                  operation="publish-one", status=409)
        expected = {"expected_revision_id": original["revision_id"]}
        self.post(self.bob, "memories", {**body, **expected}, status=404)

        def replace(assertion):
            return self.post(
                self.alice, "memories", {**body, **expected, "assertion": assertion},
                status=(200, 409),
            )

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
        self.assertEqual({item["kind"] for item in refreshed["upsert"]}, {"task", "artifact", "task_note"})
        self.assertEqual({item["revision_id"] for item in refreshed["upsert"] if "memory_id" in item},
                         {result["memories"][0]["revision_id"]})
        self.assertEqual(len(refreshed["remove"]), 1)

        admin = self.store.member("project", "operator", "admin")
        note_context = self.post(self.alice, "contexts", {"query": "release", "task_id": report_id})
        note = [item for item in note_context["items"] if "memory_id" in item]
        self.assertEqual(len(note), 1)
        self.assertEqual(self.post(self.alice, "contexts", {"query": "release"})["items"], [])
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
        self.assertIn(note[0]["revision_id"], notes["remove"])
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
        history = f"publications/{first['memory_id']}/history"
        rows = self.post(self.bob, history, {})["items"]
        self.assertEqual([row["version_id"] for row in rows], [second["revision_id"]])
        self.post(self.bob, f"memories/{first['memory_id']}/history", {}, status=404)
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
        with self.assertRaises(Problem) as rejected:
            self.legacy_memory(self.alice, {
                "scope": "team", "key": "release", "assertion": "migration selected",
                "evidence_id": evidence, "expected_revision_id": head["revision_id"],
                "depends_on": [followup["revision_id"]],
            })
        self.assertEqual(rejected.exception.code, "dependency_replaced_by_write")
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

    def test_validate_checkpoints_unchanged_view_and_keeps_generation(self):
        actor = {"workspace": "project", "principal": "alice", "role": "member"}
        source = self.source(self.alice)
        view = self.post(self.bob, "contexts", {"query": "migration"})
        ref = view["context_id"]

        def publish_batch(start, size):
            with self.store.transaction(write=True) as db:
                for index in range(start, start + size):
                    self.store.publish(db, actor, {"scope": "team", "key": f"note-{index}",
                                                   "evidence_id": source, "assertion": "gardening"})

        with patch.object(Store, "select", wraps=Store.select) as select:
            for start in (0, 50, 100):
                publish_batch(start, 50)
                self.assertEqual(self.post(self.bob, f"contexts/{ref}/validate", {"generation": 1})["status"],
                                 "valid")
            select.assert_not_called()
            publish_batch(150, 129)
            self.assertEqual(self.post(self.bob, f"contexts/{ref}/validate", {"generation": 1})["status"],
                             "valid")
            select.assert_called_once()
            select.reset_mock()
            self.post(self.bob, f"contexts/{ref}/validate", {"generation": 1})
            select.assert_not_called()
        with self.store.transaction() as db:
            self.assertEqual(db.execute("SELECT generation FROM contexts WHERE id=?", (ref,)).fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT checked_through FROM context_checks WHERE context_id=?",
                                        (ref,)).fetchone()[0], journal.watermark(db, "project"))

    def test_validate_does_not_checkpoint_a_write_after_its_snapshot(self):
        evidence = self.source(self.alice)
        view = self.post(self.bob, "contexts", {"query": "migration"})
        self.memory(self.alice, evidence, "noise", "gardening")
        route = f"contexts/{view['context_id']}/validate"
        persist = self.store.persist_validation

        def delayed(actor, ref, generation, sequence):
            self.memory(self.alice, evidence, "release", "migration approved")
            persist(actor, ref, generation, sequence)

        with patch.object(self.store, "persist_validation", side_effect=delayed):
            self.assertEqual(self.post(self.bob, route, {"generation": 1})["status"], "valid")
        self.assertEqual(self.post(self.bob, route, {"generation": 1})["status"], "refresh_required")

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

    def test_withdrawing_proposal_covers_task_and_contribution_memory(self):
        admin = self.store.member("project", "operator", "admin")
        binding = self.source(self.alice)
        proposal = self.post(self.alice, "proposals", {"title": "Prepare input", "evidence_id": binding})
        root = self.post(admin, f"proposals/{proposal['proposal_id']}/adopt", {})
        result = self.post(self.bob, "tasks", {"title": "Consume input", "requires_tasks": [root["id"]]})
        route = f"tasks/{result['id']}"
        self.post(self.bob, route + "/claim", {"expected_generation": 1})
        public = self.source(self.bob)
        contribution = self.post(self.bob, route + "/contribute", {
            "expected_generation": 2,
            "memories": [{"key": "release", "assertion": "migration", "evidence_id": public,
                          "scope": "team"}],
        })
        ctx = self.post(self.bob, "contexts", {"query": "migration", "task_id": result["id"]})
        shared = contribution["memories"][0]
        self.assertIn(shared["revision_id"], {item["revision_id"] for item in ctx["items"]})
        self.assertEqual(self.post(self.bob, "contexts", {"query": "migration"})["items"], [])
        self.post(self.bob, f"publications/{shared['revision_id']}/read", {}, status=404)
        self.post(self.alice, f"evidence/{binding}/withdraw", {})
        self.post(self.bob, route + "/read", {}, status=404)
        self.post(self.bob, f"contexts/{ctx['context_id']}/refresh", {"generation": 1}, status=404)

    def test_task_write_cannot_replace_a_migrated_room_snapshot(self):
        proof = self.source(self.alice)
        migrated = self.memory(self.alice, proof, "migration", "migration decision")
        task_id, task = self.task(self.alice, "Prepare report")
        output = self.post(self.alice, f"tasks/{task_id}/contribute", {
            "expected_generation": task["generation"],
            "memories": [{"key": "migration", "assertion": "migration draft", "scope": "team",
                          "evidence_id": proof, "expected_revision_id": migrated["revision_id"]}],
        })["memories"][0]
        standard = self.post(self.bob, "contexts", {"query": "migration"})
        self.assertEqual([item["revision_id"] for item in standard["items"]], [migrated["revision_id"]])
        scoped = self.post(self.bob, "contexts", {"query": "migration", "task_id": task_id})
        note = next(item for item in scoped["items"] if item["revision_id"] == output["revision_id"])
        self.assertEqual(note["kind"], "task_note")
        self.assertEqual(note["task_id"], task_id)
        self.post(self.bob, f"publications/{output['revision_id']}/read", {}, status=404)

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
                command = [sys.executable, "-m", "quotemem_team", "--db", self.store.path,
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

    def drop_room_schema(self, db):
        self.drop_evidence_lifecycle(db)
        for table in ("legacy_room_versions", "publication_dependencies", "publication_versions",
                      "publications", "room_members", "rooms"):
            db.execute(f"DROP TABLE {table}")

    def drop_evidence_lifecycle(self, db):
        for trigger in ("journal_evidence_change", "evidence_provenance_create", "evidence_provenance_verify"):
            db.execute(f"DROP TRIGGER {trigger}")
        for table in ("evidence_event_rooms", "evidence_event_sources", "evidence_provenance"):
            db.execute(f"DROP TABLE {table}")

    def restore_legacy_auth_schema(self, db, version):
        self.drop_room_schema(db)
        db.execute("CREATE TABLE legacy_members(workspace TEXT,principal TEXT,token_hash TEXT UNIQUE,"
                   "role TEXT NOT NULL,PRIMARY KEY(workspace,principal))")
        db.execute("INSERT INTO legacy_members SELECT m.workspace,m.principal,c.token_hash,m.role "
                   "FROM members m LEFT JOIN credentials c ON c.workspace=m.workspace "
                   "AND c.principal=m.principal AND c.revoked_at IS NULL")
        db.execute("DROP TABLE credentials")
        db.execute("DROP TABLE members")
        db.execute("ALTER TABLE legacy_members RENAME TO members")
        db.execute(f"PRAGMA user_version={version}")

    def test_schema_bootstrap_is_versioned_and_preserves_legacy_workspace(self):
        evidence = self.source(self.alice)
        memory = self.memory(self.alice, evidence, "legacy", "migration")
        with closing(sqlite3.connect(self.store.path)) as db, db:
            self.restore_legacy_auth_schema(db, 0)
            db.execute("PRAGMA application_id=0")
        Store(self.store.path)
        with closing(sqlite3.connect(self.store.path)) as db, db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], SCHEMA_VERSION)
        selected = self.post(self.bob, "contexts", {"query": "migration"})
        self.assertEqual(selected["items"][0]["revision_id"], memory["revision_id"])
        with closing(sqlite3.connect(self.store.path)) as db, db:
            db.execute("PRAGMA user_version=99")
        with self.assertRaisesRegex(RuntimeError, "newer"):
            Store(self.store.path)

    def test_team_migration_retains_lineage_and_preserves_room_boundary(self):
        member = self.bob
        outsider = self.store.member("project", "outside", "admin")
        proof = self.source(self.alice)
        parent = self.memory(self.alice, proof, "parent", "migration prerequisite")
        other_proof = self.source(self.alice)
        child = self.memory(self.alice, other_proof, "child", "migration result",
                            depends_on=[parent["revision_id"]])
        kept = self.post(member, "contexts", {"query": "migration"})
        # Recreate the v6 projection boundary while retaining the actual legacy
        # records, dependency edges, and room memberships.
        with closing(sqlite3.connect(self.store.path)) as db, db:
            self.drop_evidence_lifecycle(db)
            db.execute("DROP TABLE legacy_room_versions")
            db.execute("DELETE FROM publication_dependencies")
            db.execute("DELETE FROM publication_versions")
            db.execute("DELETE FROM publications")
            db.execute("PRAGMA user_version=6")
        with patch("quotemem_team.legacy_rooms.copy_dependencies", side_effect=RuntimeError("injected failure")):
            with self.assertRaisesRegex(RuntimeError, "injected failure"):
                Store(self.store.path)
        with closing(sqlite3.connect(self.store.path)) as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 6)
            self.assertEqual(db.execute("SELECT count(*) FROM versions").fetchone()[0], 2)
            self.assertEqual(db.execute("SELECT count(*) FROM publications").fetchone()[0], 0)
            self.assertIsNone(db.execute("SELECT 1 FROM sqlite_master WHERE name='legacy_room_versions'").fetchone())
        Store(self.store.path)
        self.post(member, f"contexts/{kept['context_id']}/refresh", {"generation": 1}, status=410)
        view = self.post(member, "contexts", {"query": "migration"})
        self.assertEqual({item["revision_id"] for item in view["items"]},
                         {parent["revision_id"], child["revision_id"]})
        self.assertTrue(all(item["evidence_mode"] == "quote" for item in view["items"]))
        self.assertEqual(self.post(outsider, "contexts", {"query": "migration"})["items"], [])
        for token, route in ((outsider, f"publications/{child['memory_id']}/read"),
                             (outsider, f"publications/{child['memory_id']}/history"),
                             (outsider, f"memories/{child['memory_id']}/history"),
                             (member, f"evidence/{proof}/read")):
            self.post(token, route, {}, status=404)
        denied = self.post(self.alice, "memories", {
            "scope": "team", "key": "bypass", "assertion": "migration", "evidence_id": proof,
        }, status=422)
        self.assertEqual(denied, {"error": "use_room_publication"})
        self.post(self.alice, f"publications/{parent['memory_id']}/withdraw", {})
        delta = self.post(member, f"contexts/{view['context_id']}/refresh", {"generation": 1})
        self.assertEqual(set(delta["remove"]), {parent["revision_id"], child["revision_id"]})
        self.post(member, f"publications/{child['memory_id']}/history", {}, status=404)

    def test_v1_context_revalidates_before_recording_its_role(self):
        view = self.post(self.alice, "contexts", {"query": "migration"})
        with closing(sqlite3.connect(self.store.path)) as db, db:
            db.execute("DROP TABLE context_roles")
            self.restore_legacy_auth_schema(db, 1)
        Store(self.store.path)
        self.post(self.alice, f"contexts/{view['context_id']}/refresh", {"generation": 1}, status=410)
        view = self.post(self.alice, "contexts", {"query": "migration"})
        with self.store.transaction(write=True) as db:
            db.execute("DELETE FROM context_roles WHERE id=?", (view["context_id"],))
        route = f"contexts/{view['context_id']}/refresh"
        with patch.object(Store, "select", wraps=Store.select) as select:
            self.assertEqual(self.post(self.alice, route, {"generation": 1})["order"], [])
            select.assert_called_once()
            select.reset_mock()
            self.post(self.alice, route, {"generation": 1})
            select.assert_not_called()

    def test_ranking_migration_invalidates_old_cutoff_proofs(self):
        evidence = self.source(self.alice)
        memory = self.memory(self.alice, evidence, "review", "已完成数据库迁移")
        # A v3 view saw this continuous sentence as a different token.
        with patch.object(Store, "select", return_value=[]):
            view = self.post(self.bob, "contexts", {"query": "数据库迁移", "max_items": 1})
        with closing(sqlite3.connect(self.store.path)) as db, db:
            self.restore_legacy_auth_schema(db, 3)
        Store(self.store.path)
        route = f"contexts/{view['context_id']}/refresh"
        self.post(self.bob, route, {"generation": 1}, status=410)
        rebuilt = self.post(self.bob, "contexts", {"query": "数据库迁移", "max_items": 1})
        self.assertEqual([item["revision_id"] for item in rebuilt["items"]], [memory["revision_id"]])

    def test_credentials_migration_preserves_tokens_and_rolls_back_on_failure(self):
        retired = self.store.member("project", "retired", "member")
        self.store.revoke_member("project", "retired")
        with closing(sqlite3.connect(self.store.path)) as db, db:
            self.restore_legacy_auth_schema(db, 4)
            db.execute("CREATE TABLE credentials(collision TEXT)")
        with self.assertRaisesRegex(sqlite3.OperationalError, "credentials already exists"):
            Store(self.store.path)
        with closing(sqlite3.connect(self.store.path)) as db, db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 4)
            self.assertEqual(db.execute("SELECT token_hash FROM members WHERE principal='alice'").fetchone()[0],
                             sha256(self.alice.encode()).hexdigest())
            self.assertIsNone(db.execute("SELECT 1 FROM sqlite_master WHERE name='members_v4'").fetchone())
            db.execute("DROP TABLE credentials")
        Store(self.store.path)
        self.assertEqual(self.post(self.alice, "identity", {})["principal"], "alice")
        self.post(retired, "identity", {}, status=401)
        with self.store.transaction() as db:
            self.assertEqual([row["name"] for row in db.execute("PRAGMA table_info(members)")],
                             ["workspace", "principal", "role"])

    def test_store_wont_initialize_an_unrelated_database(self):
        other = str(self.store.path) + ".external"
        with closing(sqlite3.connect(other)) as db, db:
            db.execute("CREATE TABLE provider_data(content TEXT)")
        with self.assertRaisesRegex(RuntimeError, "not a recognized workspace"):
            Store(other)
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
