"""Confirmed decisions only, from a user's words through a teammate's task."""
from unittest import TestCase
from unittest.mock import patch
from urllib.error import HTTPError

from quotemem_team import decision_policy as rules
from test_handoff import HandoffFixture


class RuleTest(TestCase):
    def test_realistic_short_commitments(self):
        for message, key in (
            ("以后所有服务统一用 PostgreSQL。", "policy.database.all"),
            ("我们决定缓存用 Redis。", "policy.cache.all"),
            ("缓存从 Redis 改用 Caffeine。", "policy.cache.all"),
            ("订单服务缓存统一用 Caffeine", "policy.cache.订单服务"),
            ("网关发布改到周五", "policy.release.网关"),
            ("支付模块以后交给小李维护。", "policy.owner.支付模块"),
            ("先不做微服务了，直接单体上线。", "policy.architecture.all"),
            ("采用微服务架构", "policy.architecture.all"),
            ("【storage】以后统一采用 MySQL", "storage"),
            ("We decided to use Redis for caching.", "policy.cache.all"),
        ):
            with self.subTest(message=message):
                self.assertEqual(rules.candidate(message)[0], key)
        self.assertIn("负责人：小李", rules.candidate("支付模块以后交给小李维护。")[1])

    def test_ideas_questions_and_private_text(self):
        for message in ("应该统一用 Redis 缓存吗？", "帮我改用 Caffeine 缓存", "请给服务接入 MySQL",
                        "我们考虑以后统一用 MySQL", "如果统一用 Redis 缓存", "建议统一用 MySQL",
                        "以后统一用 PostgreSQL，密码是 hello", "那就按小王的方案来吧。",
                        "Please switch to MySQL", "We might switch to PostgreSQL.", "之前缓存采用 Redis"):
            with self.subTest(message=message):
                self.assertIsNone(rules.candidate(message))


class PolicyTest(HandoffFixture):
    room = {"room_id": "launch"}
    task = "帮我给订单服务接入 Redis 缓存。"

    def capture(self, text):
        return self.alice.post("handoffs/capture", dict(self.room, natural=True, text=text))

    def check(self, task=None, client=None):
        return (client or self.bob).post("handoffs/check", dict(self.room, task=task or self.task))["conflict"]

    def approve(self, draft):
        return self.alice.post("handoffs/drafts/" + draft["draft_id"] + "/confirm", self.room)["revision_id"]

    def test_change_history_access_and_invalidation(self):
        first = self.approve(self.capture("缓存统一用 Redis。"))
        self.assertEqual(self.capture("缓存统一用 Redis。")["state"], "unchanged")
        update = self.capture("缓存统一改用 Caffeine，因为降低运维成本。")
        self.assertIsNone(self.check())
        preview, = self.alice.post("handoffs/drafts/list", self.room)["items"]
        self.assertIn("Redis", preview["previous"])
        current = self.approve(update)
        found = self.check()
        self.assertEqual((found["requested"], found["current"], found["reason"]), ("Redis", "Caffeine", "降低运维成本"))
        self.assertEqual(found["revision_id"], current)
        detail = self.bob.post("handoffs/read", dict(self.room, key=found["key"]))
        self.assertEqual(detail["history"][0]["revision_id"], first)
        self.assertEqual(detail["current"]["revision_id"], current)
        self.assertEqual(self.check("Please add Redis caching to the orders service")["revision_id"], current)
        for request in ("帮我给订单服务接入 Caffeine 缓存", "帮我比较 Redis 缓存和 Caffeine",
                        "帮我移除 Redis 缓存", "介绍一下 Redis 缓存", "帮我把 Redis 缓存换成 Caffeine",
                        "配置 Redis 消息队列", "帮我接入 Redis 分布式锁", "帮我写 Redis 缓存文档",
                        "帮我看看 Redis 缓存的实现", "请检查当前 Redis 缓存接入情况", "帮我把 Redis 缓存删掉",
                        "Please review the existing Redis cache", "帮我把 Redis 缓存换成本地方案",
                        "帮我用 MySQL 建表", "帮我接入 Redis 缓存，密码是 test"):
            with self.subTest(request=request):
                self.assertIsNone(self.check(request))
        with self.assertRaises(HTTPError) as err:
            self.check(client=self.eve)
        self.assertEqual(err.exception.code, 404)
        err.exception.close()
        self.alice.post(f"memories/{current}/withdraw", {})
        self.assertIsNone(self.check())
        self.assertIsNone(self.check("帮我接入 Caffeine 缓存"))

    def test_specific_scope_beats_room_default(self):
        self.approve(self.capture("缓存统一用 Caffeine"))
        self.approve(self.capture("订单服务缓存统一用 Redis"))
        self.assertIsNone(self.check())
        self.assertEqual(self.check("帮我给支付服务接入 Redis 缓存")["current"], "Caffeine")
        self.assertEqual(self.check("帮我给订单服务接入 Caffeine 缓存")["current"], "Redis")

    def test_legacy_key_and_member_cannot_replace_another_authors_policy(self):
        self.approve(self.capture("【缓存】决定缓存统一改用 Caffeine"))
        self.assertEqual(self.check()["key"], "缓存")
        change = self.bob.post("handoffs/capture", dict(self.room, natural=True, text="【缓存】缓存统一用 Redis"))
        pending, = self.bob.post("handoffs/drafts/list", self.room)["items"]
        self.assertTrue(pending["review_only"])
        self.assertIn("Caffeine", pending["previous"])
        with self.assertRaises(HTTPError) as error:
            self.bob.post("handoffs/drafts/" + change["draft_id"] + "/confirm", self.room)
        self.assertEqual(error.exception.code, 409)
        error.exception.close()
        self.assertEqual(self.check()["current"], "Caffeine")

    def test_paid_fallback_requires_server_opt_in_and_uses_two_literal_checks(self):
        from quotemem_team import decision_semantics as ds
        from quotemem_team.__main__ import handler
        from test_decision_semantics import reply
        model = ds.DecisionModel(ds.BASE, ds.MODEL, "fixture")
        self.server.RequestHandlerClass = handler(self.store, compat_workspace="demo", decision_room="launch",
                                                  decision_model=model)
        msg = "委员会已批准移动端采用原生渲染"
        route = "handoffs/interpret"
        first = reply(items=[{"i": 0, "kind": "decision", "decision": msg, "owner": "猜测"}])
        second = reply(keep=[{"i": 0, "kind": "decision", "owner": False, "reason": False}])
        with patch.object(model, "complete", side_effect=[first, second]) as calls:
            with patch.dict("os.environ", TEAM_LIVE_DECISIONS="0"), self.assertRaises(HTTPError) as disabled:
                self.alice.post(route, dict(self.room, text=msg))
            disabled.exception.close()
            calls.assert_not_called()
            with patch.dict("os.environ", TEAM_LIVE_DECISIONS="1"):
                result = self.alice.post(route, dict(self.room, text=msg))
            self.assertEqual(calls.call_count, 2)
        self.assertEqual(result["state"], "pending")
        draft, = self.alice.post("handoffs/drafts/list", self.room)["items"]
        self.assertEqual(draft["record"], "决定：" + msg)
        self.assertFalse(self.bob.post("handoffs/read", self.room)["recent"])

    def test_semantic_provider_rechecks_before_and_after_inference(self):
        from quotemem_team import decision_semantics as ds
        source = "委员会已批准移动端采用原生渲染"
        # Unrecognized standalone commitment. The provider supplies offsets only.
        spans = {"decision": [0, len(source)], "kind": "decision"}
        auth = "Bearer " + self.alice.token
        def invoke(message, provider):
            return rules.interpret(self.store, "demo", auth, {**self.room, "text": message}, provider)
        self.assertTrue(ds.eligible(source))
        self.assertIsNone(rules.candidate(source))
        self.assertEqual(invoke("密码已经改用 secret", self.fail)["state"], "unmatched")
        self.assertEqual(invoke("缓存统一用 Redis", self.fail)["state"], "unmatched")
        with patch.object(ds.DecisionModel, "__call__", return_value={0: spans}) as model:
            result = invoke(source, model)
            self.assertEqual(result["state"], "pending")
            self.assertFalse(self.bob.post("handoffs/drafts/list", self.room)["items"])
            self.approve(result)
        def revoke(_):
            self.alice.post("rooms/launch/members", {"principal": "bob", "role": "remove"})
            return {0: spans}
        auth = "Bearer " + self.bob.token
        from quotemem_team.store import Problem
        with self.assertRaises(Problem):
            invoke(source, revoke)
