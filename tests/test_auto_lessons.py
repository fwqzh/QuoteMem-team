from concurrent.futures import ThreadPoolExecutor
from urllib.error import HTTPError

from test_handoff import HandoffFixture


class AutoLessonsTest(HandoffFixture):
    room = {"room_id": "launch"}
    summary = "问题：网关缓存重复命中\n修复：读取时去掉多余空格\n验证：回归测试通过"

    def capture(self, record=summary, runner="pytest", *, client=None, **extra):
        return (client or self.alice).post("lessons/capture", {**self.room, "record": record, "runner": runner, **extra})

    def drafts(self, client=None):
        return (client or self.alice).post("handoffs/drafts/list", self.room)["items"]

    def decide(self, result, action="confirm", client=None):
        return (client or self.alice).post("handoffs/drafts/" + result["draft_id"] + "/" + action, self.room)

    def error(self, code, method, *args, **kwargs):
        with self.assertRaises(HTTPError) as exc:
            method(*args, **kwargs)
        self.assertEqual(exc.exception.code, code)
        exc.exception.close()

    def recall(self):
        return self.bob.post("contexts", {**self.room, "shared_only": True, "query": "网关缓存"})["items"]

    def test_concurrent_dedup_recall_withdrawal_and_replay(self):
        with ThreadPoolExecutor(4) as pool:
            results = list(pool.map(lambda _: self.capture(), range(4)))
        self.assertCountEqual([r["state"] for r in results], ["shared"] + ["duplicate"] * 3)
        revision = results[0]["revision_id"]
        self.assertEqual({r["revision_id"] for r in results}, {revision})
        self.assertEqual(self.capture(client=self.bob)["state"], "duplicate")
        self.assertEqual([r["assertion"] for r in self.recall()], [self.summary])
        self.assertTrue(self.alice.post(f"memories/{revision}/withdraw", {})["receipt_id"])
        self.assertEqual(self.capture()["state"], "withdrawn")
        self.assertFalse(self.recall())

    def test_private_review_and_conflicts_keep_current_until_confirmed(self):
        pending = self.capture(runner="none")
        self.assertEqual(pending["reason"], "unverified")
        self.assertEqual(pending, self.capture(runner="none"))
        self.assertFalse(self.drafts(self.bob))
        self.assertFalse(self.recall())
        self.error(404, self.decide, pending, client=self.bob)
        self.decide(pending)
        self.assertEqual(self.recall()[0]["assertion"], self.summary)
        changed = self.summary.replace("去掉多余空格", "统一转换成小写")
        other = self.capture(changed, client=self.bob)
        self.assertTrue(self.drafts(self.bob)[0]["review_only"])
        self.error(409, self.decide, other, client=self.bob)
        update = self.capture(changed)
        self.assertEqual(update["reason"], "conflict")
        self.assertEqual(self.drafts()[0]["previous"], self.summary)
        self.assertEqual(self.recall()[0]["assertion"], self.summary)
        self.decide(update)
        self.assertEqual(self.recall()[0]["assertion"], changed)
        self.assertEqual(self.drafts(self.bob)[0]["blocked"], "revision_conflict")

    def test_review_risk_and_reject_sensitive_or_untrusted_overrides(self):
        guarded = self.capture(needs_review=True)
        self.assertEqual(guarded["reason"], "review")
        self.decide(guarded, "dismiss")
        self.error(422, self.capture, needs_review=1)
        for phrase in ("团队决定周五上线", "未通过", "迁移数据"):
            record = self.summary.replace("读取时", phrase)
            pending = self.capture(record)
            self.assertEqual(pending["reason"], "review")
            self.decide(pending, "dismiss")
            self.assertEqual(self.capture(record)["state"], "dismissed")
        for phrase in ("api_key=demo", "foo@example.com", "私聊", "Bearer demo", "/Users/a", "ＳＫ-abc", "a\nb"):
            self.error(422, self.capture, self.summary.replace("读取时", phrase))
        self.error(422, self.capture, key="gateway")
        self.error(422, self.capture, runner="pretend")
        self.error(404, self.capture, client=self.eve)
        self.alice.post("rooms", {"room_id": "locked", "position": {"purpose": "Review"}})
        self.error(409, self.capture, room_id="locked")
        self.assertFalse(self.drafts())
        self.assertFalse(self.recall())
