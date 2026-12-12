"""Room decision and attribution checks on isolated QuoteMem/HeavenBase workspaces."""

from contextlib import closing
from http.server import ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
import unittest
from urllib.error import HTTPError

import httpx

from quotemem_team import journal, memory_index, semantic
from quotemem_team.__main__ import handler
from quotemem_team.mcp import Bridge
from quotemem_team.store import Store


class HandoffFixture(unittest.TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(TemporaryDirectory())) / "team"
        self.store = self.enterContext(closing(Store(self.path)))
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), handler(self.store, compat_workspace="demo"))
        thread = Thread(target=self.server.serve_forever, args=(0.01,), daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        self.alice = Bridge(self.url, "demo", self.store.member("demo", "alice", "admin"))
        self.bob = Bridge(self.url, "demo", self.store.member("demo", "bob", "member"))
        self.eve = Bridge(self.url, "demo", self.store.member("demo", "eve", "member"))
        self.alice.post("rooms", {"room_id": "launch"})
        self.alice.post("rooms/launch/members", {"principal": "bob", "role": "member"})
        self.topic = {"room_id": "launch", "key": "gateway"}

    def chat(self, speaker, statement, session):
        r = httpx.post(self.url + "/add", headers={"Authorization": "Bearer " + self.alice.token},
                       json={"source_metadata_version": 1, "user_id": "launch", "session_id": session,
                             "request_id": session, "messages": [
                                 {"speaker": speaker, "role": "user", "content": statement}]})
        self.assertEqual(r.status_code, 200, r.text)
        return self.bob.post("states", {"room_id": "launch", "speaker": speaker,
                                       "session_id": session})["states"][0]["current"]

    def proposal(self, record, **options):
        return self.alice.post("handoffs/propose", {**self.topic, "source": "minutes", "record": record,
                                                    "allow_declared": True, **options})["revision_id"]

    def confirm(self, ref):
        self.alice.post(f"memories/{ref}/confirm", {})

    def view(self, **options):
        return self.bob.post("handoffs/read", {**self.topic, **options})


class HandoffTest(HandoffFixture):
    def test_decision_as_of_across_compaction_and_replacement(self):
        first = self.proposal("Decision: Thursday\nAnnouncer: Data Engineering\nReviewer: Li")
        self.assertIsNone(self.view()["current"])
        self.confirm(first)
        initial = self.view()["current"]
        self.assertEqual(initial["responsibility"]["status"], "unresolved")
        self.assertIsNone(initial["responsibility"]["owner"])
        seq = initial["valid_from_seq"]
        second = self.proposal("决定：周五\n原因：验收延期\n负责人：小梅\n备份：小周", expected_revision_id=first)
        self.confirm(second)
        with self.store.transaction(write=True) as db:
            journal.compact(db, "demo", 0)
        result = self.view()
        self.assertEqual(result["current"]["responsibility"]["owner"], "小梅")
        self.assertEqual(result["current"]["reason"], "验收延期")
        self.assertEqual(result["history"][0]["responsibility"]["announcer"], "Data Engineering")
        self.assertEqual(result["history"][0]["valid_to_seq"], result["current"]["valid_from_seq"])
        self.assertEqual(self.view(at_seq=seq)["current"], initial)
        self.assertFalse(self.view(history_limit=0)["history"])
        past = self.bob.post("states", {**self.topic, "principal": "alice", "at_seq": seq})
        self.assertEqual(past["states"][0]["current"]["revision_id"], first)
        self.assertNotIn(second, str(past))
        self.assertNotIn("周五", str(past))
        self.assertEqual(self.bob.post("states", {**self.topic, "principal": "alice", "at_seq": 0})["states"], [])
        self.alice.post(f"memories/{second}/withdraw", {})
        self.assertIsNone(self.view()["current"])
        self.assertNotIn("小梅", str(self.view()))
        self.assertEqual(self.view(at_seq=seq)["current"]["revision_id"], first)

    def test_speaker_search_and_distinct_principals_with_projection_rebuild(self):
        selector = {"room_id": "launch", "shared_only": True, "query": "Mei", "max_items": 1}
        before = self.bob.post("contexts", selector)
        self.assertFalse(before["items"])
        note = self.chat("Mei", "Launch Friday.", "release")
        self.assertEqual((note["speaker"], note["recorded_by"]), ("Mei", "alice"))
        self.assertEqual(self.bob.post("states", {"room_id": "launch", "principal": "alice"})["states"], [])
        patch_data = self.bob.post(f"contexts/{before['context_id']}/refresh", {"generation": 1})
        self.assertEqual(patch_data["upsert"][0]["speaker"], "Mei")
        with self.store.transaction(write=True) as db:
            memory_index.rebuild_projection(db)
        for q in ("Mei", "release"):
            response = httpx.post(self.url + "/search", json={"user_id": "launch", "query": q},
                                  headers={"Authorization": "Bearer " + self.bob.token})
            self.assertEqual(response.json()["data"][0]["id"], note["revision_id"])
        with self.store.transaction(write=True) as db:
            db.execute("UPDATE memory_index_coverage SET indexed_through=NULL")
        self.assertEqual(self.bob.post("contexts", selector)["items"], patch_data["upsert"])
        self.alice.post(f"evidence/{note['evidence']['id']}/withdraw", {})
        self.assertFalse(self.bob.post("contexts", selector)["items"])
        self.assertFalse(self.bob.post("states", {"room_id": "launch", "speaker": "Mei"})["states"])

    def test_mcp_chained_sources_idempotency_and_withdrawal(self):
        refs = [self.chat("Li", "Build is ready.", "engineering"),
                self.chat("Mei", "Acceptance still running.", "qa")]
        args = {**self.topic, "record": "Decision: Delay release\nOwner: DevOps\nBackup: Sam",
                "source": "standup", "depends_on": [x["revision_id"] for x in refs],
                "allow_declared": True, "operation_id": "handover-2"}
        call = {"name": "memory_handoff_propose", "arguments": args}
        draft = self.alice.call(call)
        self.assertFalse(draft["isError"], draft)
        self.assertEqual(self.alice.call(call), draft)
        self.confirm(draft["structuredContent"]["revision_id"])
        read = {"name": "memory_handoff", "arguments": self.topic}
        result = self.bob.call(read)["structuredContent"]
        self.assertEqual({(x["session_id"], x["speaker"]) for x in result["support"]},
                         {("engineering", "Li"), ("qa", "Mei")})
        self.assertEqual(self.eve.call(read)["structuredContent"], {"error": "not_found"})
        selector = {"room_id": "launch", "shared_only": True, "query": "DevOps"}
        view = self.bob.post("contexts", selector)
        self.assertEqual(view["items"][0]["responsibility"]["owner"], "DevOps")
        self.alice.post(f"evidence/{refs[0]['evidence']['id']}/withdraw", {})
        self.assertIsNone(self.view()["current"])
        self.assertFalse(self.bob.post(f"contexts/{view['context_id']}/refresh", {"generation": 1})["order"])

    def test_ambiguous_roles_and_policy(self):
        for note in ("Decision: Go\nOwner: TBD", "Owner: Li", "Decision: Go\nOwner: Li\n负责人：Mei",
                     "Decision: Go\nOwner: Data Engineering to post the name"):
            with self.assertRaises(HTTPError) as rejected:
                self.proposal(note)
            self.assertEqual(rejected.exception.code, 422)
        self.alice.post("rooms", {"room_id": "governed", "position": {"purpose": "Quality"}})
        with self.assertRaises(HTTPError) as rejected:
            self.proposal("Decision: Go", room_id="governed")
        self.assertEqual(rejected.exception.code, 409)
        with self.store.transaction() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM evidence").fetchone()[0], 0)

    def test_recent_decisions_apply_visibility_and_time_before_the_limit(self):
        args = {"name": "memory_handoff", "arguments": {"room_id": "launch"}}
        self.chat("Li", "unrelated chat", "qa")
        for i in range(11):
            self.confirm(self.proposal(f"Decision: Release {i}", key=f"release-{i:02}"))
        self.proposal("Decision: Pending")
        recent = self.bob.call(args)["structuredContent"]["recent"]
        self.assertEqual([row["decision"] for row in recent], [f"Release {i}" for i in range(10, 0, -1)])
        self.assertNotIn("evidence", recent[0])
        self.assertTrue(self.eve.call(args)["isError"])
        args["arguments"]["at_seq"] = recent[-1]["valid_from_seq"]
        earlier = self.bob.call(args)["structuredContent"]["recent"]
        self.assertEqual([row["key"] for row in earlier], ["release-01", "release-00"])

    def test_index_follower_handles_compaction_and_rechecks_visibility(self):
        calls = []

        def embed(texts):
            calls.append(texts)
            return [semantic.VECTOR.pack(1, *([0.0]*1023)) for _ in texts]

        follower = semantic.follow_room(self.store, "demo", "launch", embed, interval=0)
        self.assertEqual(next(follower)["added"], 0)
        first = self.proposal("Decision: Thursday")
        self.confirm(first)
        self.assertEqual(next(follower)["mode"], "incremental")
        second = self.proposal("Decision: Friday", expected_revision_id=first)
        self.confirm(second)
        with self.store.transaction(write=True) as db:
            journal.compact(db, "demo", 0)
        self.assertEqual(next(follower)["mode"], "full")
        follower.close()
        self.assertEqual(calls, [["Decision: Thursday"], ["Decision: Friday"]])
        with self.store.transaction() as db:
            self.assertEqual([r[0] for r in db.execute("SELECT revision_id FROM room_memory_vectors")], [second])

    def test_pre_upgrade_import_is_searchable_after_migration(self):
        note = self.chat("Mina", "Release on Tuesday.", "launch-room")
        with self.store.transaction(write=True) as db:
            db.execute("DROP TRIGGER room_interval_head")
            db.execute("DROP TABLE room_intervals")
            db.execute("DROP TABLE room_messages")
            db.execute("DELETE FROM memory_postings WHERE term='text:mina'")
            db.execute("PRAGMA user_version=18")
        with closing(Store(self.path)) as upgraded:
            with upgraded.transaction() as db:
                actor = upgraded.authenticate(db, "demo", "Bearer " + self.bob.token)
                found = upgraded.select(db, actor, "Mina", 6000, shared_only=True, room="launch")
                self.assertEqual(found[0]["revision_id"], note["revision_id"])
                self.assertEqual(found[0]["speaker"], "Mina")
