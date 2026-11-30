"""Run the production storage interface against the pinned QuoteMem runtime."""

import sqlite3
from contextlib import closing, contextmanager
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from http.server import ThreadingHTTPServer
from urllib.error import HTTPError

from quotemem_team.__main__ import handler
from quotemem_team.client import WorkspaceClient
from quotemem_team.legacy_import import migrate_legacy
from quotemem_team.migrations import migrate
from quotemem_team.rooms import create, set_member
from quotemem_team.store import Store


class LegacyFixture(Store):
    """Produce representative old data without an application fallback mode."""

    def __init__(self, path):
        self.path = path
        with closing(sqlite3.connect(path, isolation_level=None)) as db:
            db.execute("PRAGMA foreign_keys=ON")
            migrate(db, self.initial_schema())

    @contextmanager
    def transaction(self, *, write=False):
        with closing(sqlite3.connect(self.path, isolation_level=None)) as db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            with db:
                yield db


class HeavenBaseRoomTest(unittest.TestCase):
    def server(self, store):
        service = ThreadingHTTPServer(("127.0.0.1", 0), handler(store))
        thread = Thread(target=service.serve_forever, args=(0.01,), daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(service.server_close)
        self.addCleanup(service.shutdown)
        return f"http://127.0.0.1:{service.server_port}"

    def test_migrates_actual_versions_audiences_receipts_and_contexts(self):
        folder = self.enterContext(TemporaryDirectory())
        root = Path(folder)
        legacy = LegacyFixture(root / "legacy.sqlite3")
        owner = legacy.member("team", "owner", "admin")
        peer = legacy.member("team", "peer", "member")
        outsider = legacy.member("team", "outsider", "member")
        with legacy.transaction(write=True) as db:
            actor = legacy.authenticate(db, "team", f"Bearer {owner}")
            create(db, actor, {"room_id": "dfx"})
            set_member(db, actor, "dfx", "peer", "member")
            quote = legacy.evidence(db, actor, {"quote": "DFX 延迟源于连接池", "source": "run:42",
                                               "evidence_mode": "quote", "scope": "room:dfx"})["evidence_id"]
            first = legacy.publish(db, actor, {"key": "dfx_root", "assertion": "连接池容量不足",
                                               "scope": "room:dfx", "evidence_id": quote})
            latest = legacy.publish(db, actor, {"key": "dfx_root", "assertion": "DFX 连接池待队列耗尽",
                                                "scope": "room:dfx", "evidence_id": quote,
                                                "expected_revision_id": first["revision_id"]})
            member = legacy.authenticate(db, "team", f"Bearer {peer}")
            view = legacy.build(db, member, {"query": "DFX 连接池"})
        with legacy.transaction(write=True) as db:
            for table in ("withdrawal_receipt_jobs", "withdrawal_segments", "withdrawal_receipts"):
                db.execute(f"DROP TABLE {table}")
            db.execute("DROP TRIGGER withdraw_narrowed_copies")
            db.execute("DROP TRIGGER journal_memory_index_coverage")
            for table in ("room_evidence_spans", "sharing_candidates", "room_intakes", "memory_postings",
                          "context_room_filters", "position_heads", "position_versions", "actor_credentials",
                          "memory_index_coverage"):
                db.execute(f"DROP TABLE {table}")
            db.execute("PRAGMA user_version=8")
        migration = migrate_legacy(legacy.path, root / "authority")
        self.assertEqual(migration["source_schema"], 8)
        counts = migration["counts"]
        self.assertEqual((counts["memories"], counts["versions"], counts["contexts"]), (1, 2, 1))
        authority = Store(root / "authority")
        self.addCleanup(authority.close)
        url = self.server(authority)
        editor = WorkspaceClient(url, "team", owner)
        member = WorkspaceClient(url, "team", peer)
        other = WorkspaceClient(url, "team", outsider)
        history = member.post(f"memories/{first['memory_id']}/history", {})
        self.assertEqual([row["revision_id"] for row in history["versions"]],
                         [latest["revision_id"], first["revision_id"]])
        self.assertEqual(member.post(f"evidence/{quote}/read", {})["quote"], "DFX 延迟源于连接池")
        self.assertEqual(other.post("contexts", {"query": "DFX 连接池"})["items"], [])
        with self.assertRaises(HTTPError) as response:
            other.post(f"evidence/{quote}/read", {})
        self.assertEqual(response.exception.code, 404)
        unchanged = member.post(f"contexts/{view['context_id']}/refresh", {"generation": 1})
        self.assertEqual(unchanged["order"], [latest["revision_id"]])
        editor.post(f"evidence/{quote}/withdraw", {})
        refreshed = member.post(f"contexts/{view['context_id']}/refresh", {"generation": 1})
        self.assertEqual(refreshed["remove"], [latest["revision_id"]])
        self.assertEqual(refreshed["order"], [])
        # Simulate losing a publication response by discarding the first
        # response and submitting the exact request with its original key.
        evidence = editor.post("evidence", {"quote": "rollout verified", "source": "run:43",
                                            "scope": "room:dfx"})["evidence_id"]
        request = {"scope": "room:dfx", "key": "rollout", "assertion": "rollout verified",
                   "evidence_id": evidence, "allow_declared": True}
        editor.post("memories", request, operation_id="lost-response")
        receipt = editor.post("memories", request, operation_id="lost-response")
        editor.post(f"memories/{receipt['revision_id']}/confirm", {})
        self.assertEqual(len(member.post(f"memories/{receipt['memory_id']}/history", {})["versions"]), 1)
        with legacy.transaction() as db:
            self.assertEqual(db.execute("SELECT withdrawn FROM evidence WHERE id=?", (quote,)).fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT count(*) FROM memories").fetchone()[0], 1)

    def test_foreign_key_failure_never_publishes_migrated_destination(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            legacy = LegacyFixture(root / "legacy.sqlite3")
            with closing(sqlite3.connect(legacy.path)) as raw, raw:
                raw.execute("INSERT INTO versions(id,memory_id,assertion,evidence_id,author) VALUES ('1','missing','x','invalid','a')")
            with self.assertRaises(RuntimeError):
                migrate_legacy(legacy.path, root / "authority")
            self.assertFalse((root / "authority").exists())
