"""Chronological changes, private disagreements and withdrawal of a linked source."""

import json
import unittest
from unittest.mock import patch

from quotemem_team import decision_changes as dc, decision_semantics as ds
from quotemem_team.__main__ import handler
import test_decision_semantics as fixtures
from test_handoff import HandoffFixture

OLD = "【gateway】我们决定网关周四上午十点发布。"
NO = "【gateway】我反对网关周四上午十点发布，回归测试还没结束。"
NEW = "【gateway】团队最终决定网关从周四上午十点改到周五下午三点发布。"


class ChangeTest(unittest.TestCase):
    def test_numbered_excerpts_are_bound_to_one_message(self):
        target = "【gateway】建议把发布时间改到周五。第二句。"
        windows = [(target, [OLD])]
        item = {"i": 0, "p": 0, "status": "adopted", "before": 0, "after": 0}
        for bad in ({"p": -1}, {"i": True}, {"before": 1}, {"after": 5}, {"after": False}):
            self.assertFalse(dc.decode(fixtures.reply(items=[{**item, **bad}]), windows))
        found = dc.decode(fixtures.reply(items=[item]), windows)
        self.assertEqual(found[0]["status"], "proposed")
        self.assertEqual(target[slice(*found[0]["decision"])], target.split("。")[0] + "。")
        vote = {"i": 0, "relation": "enacted", "left": "周四", "right": "周五"}
        self.assertEqual(dc.checked(fixtures.reply(keep=[vote]), windows, found)[0]["status"], "proposed")
        for bad in ({"left": "周二"}, {"right": "第二句"}, {"relation": "compatible"}, {"i": True}):
            self.assertFalse(dc.checked(fixtures.reply(keep=[{**vote, **bad}]), windows, found))

    def test_history_respects_topic_and_window(self):
        with patch.object(dc, "HISTORY", 2):
            h = dc.History()
            h.add("a", OLD)
            h.add("b", OLD.replace("gateway", "mobile"))
            self.assertEqual(h.search(NEW), ["a"])
            h.add("c", "无关消息")
            self.assertNotIn("a", h.search(NEW))

    def test_only_reviewer_accepted_items_survive_with_correct_sparse_indexes(self):
        cases = [("irrelevant", []), (NO, [OLD]), (NEW, [OLD])]
        items = [{"i": i, "p": 0, "status": "proposed", "before": 0, "after": 0} for i in [2, 1]]
        matches = dc.decode(fixtures.reply(items=items), cases)
        payload = json.loads(dc.check_body(cases, matches)["messages"][1]["content"])
        self.assertEqual([r["later"] for r in payload], [NEW, NO])
        result = dc.checked(fixtures.reply(keep=[
            {"i": 0, "relation": "enacted", "left": "周四", "right": "周五"}]), cases, matches)
        self.assertEqual(list(result), [2])
        self.assertEqual(result[2]["status"], "adopted")


class ChangeFlowTest(HandoffFixture):
    room = fixtures.DiscoveryTest.room
    send = fixtures.DiscoveryTest.send
    pending = fixtures.DiscoveryTest.pending
    error = fixtures.DiscoveryTest.error

    def setUp(self):
        super().setUp()
        self.model = ds.DecisionModel(ds.BASE, ds.MODEL, "fixture")
        self.server.RequestHandlerClass = handler(self.store, compat_workspace="demo",
                                                  decision_room="launch", decision_model=self.model)

    def scan(self, client=None, **opts):
        return (client or self.alice).post("handoffs/changes", {**self.room, **opts})

    def decide(self, draft, action="confirm"):
        return self.alice.post(f"handoffs/drafts/{draft['draft_id']}/{action}", self.room)

    def seed(self):
        self.send([("Alice", "user", OLD)])
        previous, = self.pending()
        self.decide(previous)
        self.assertEqual(self.scan()["evaluated"], 0)

    def reply(self, body):
        cases = json.loads(body["messages"][1]["content"])
        if "t" in cases[0]:
            items = []
            for case in reversed(cases):
                old = next(p for p in case["p"] if p["sentences"].get("0") == OLD)
                items.append({"i": case["i"], "p": old["id"], "status": "proposed", "before": 0, "after": 0})
            return fixtures.reply(items=items)
        return fixtures.reply(keep=[
            {"i": case["i"], "relation": "objection" if case["b"] == NO else "enacted",
             "left": "周四", "right": "反对" if case["b"] == NO else "周五"} for case in cases])

    def chain(self):
        self.seed()
        self.send([("Someone", "user", "unrelated") for _ in range(15)] +
                  [("QA", "user", NO), ("Owner", "user", NEW)], key="change")
        with patch.object(self.model, "complete", side_effect=self.reply) as provider:
            self.assertEqual(self.scan()["drafted"], 2)
            self.assertEqual(self.scan()["evaluated"], 0)
            self.assertEqual(provider.call_count, 2)
        rows = {draft.get("change_status"): draft for draft in self.pending()}
        return rows["objected"], rows["adopted"]

    def test_cross_speaker_chain_requires_review_then_cascades(self):
        objection, change = self.chain()
        self.assertFalse(self.pending(self.bob))
        self.assertTrue(objection["review_only"])
        self.error(409, self.decide, objection)
        self.assertIn("周四", self.view()["current"]["decision"])
        self.assertEqual(change["objections"][0]["speaker"], "QA")
        self.assertEqual(self.decide(change), self.decide(change))
        view = self.view()
        link = view["current"]["transition"]
        self.assertEqual((link["previous_speaker"], link["speaker"]), ("Alice", "Owner"))
        self.assertEqual(link["objections"][0]["statement"], NO)
        self.assertIn("周四", view["history"][0]["decision"])
        dissent = next(s for s in view["support"] if s["speaker"] == "QA")
        self.alice.post(f"evidence/{dissent['evidence_id']}/withdraw", {})
        self.assertIsNone(self.view()["current"])

    def test_dismissed_objection_cannot_be_shared_through_another_draft(self):
        objection, change = self.chain()
        self.decide(objection, "dismiss")
        self.error(409, self.decide, change)
        self.assertIn("周四", self.view()["current"]["decision"])

    def test_never_sends_other_users_sessions_secrets_or_assistant_messages(self):
        self.error(404, self.scan, self.eve)
        self.error(404, self.scan, room_id="other")
        self.error(422, self.scan, target=NEW)
        self.send([("Bob", "user", OLD)], member=self.bob)
        self.send([("A", "user", OLD)], session="private", key="outside")
        self.send([("AI", "assistant", OLD), ("A", "user", OLD + " API_KEY=demo"),
                   ("Owner", "user", NEW)])
        with patch.object(self.model, "complete") as provider:
            self.assertEqual(self.scan()["evaluated"], 0)
            provider.assert_not_called()

    def test_second_pass_failure_does_not_consume_the_cursor(self):
        self.seed()
        self.send([("Owner", "user", NEW)], key="update")
        with patch.object(self.model, "complete", side_effect=[
                fixtures.reply(items=[{"i": 0, "p": 0, "status": "adopted", "before": 0, "after": 0}]),
                OSError("provider")]):
            self.error(502, self.scan)
        with patch.object(self.model, "complete", side_effect=self.reply):
            self.assertEqual(self.scan()["drafted"], 1)

    def test_different_old_evidence_cannot_overwrite_current_plan(self):
        self.seed()
        self.send([("B", "user", "【gateway】我们决定网关周三发布。")], key="other")
        self.decide(self.pending()[0])
        self.send([("Owner", "user", NEW)], key="update")
        with patch.object(self.model, "complete", side_effect=self.reply):
            self.assertEqual(self.scan()["drafted"], 1)
        change = next(d for d in self.pending() if d.get("change_status"))
        self.assertTrue(change["review_only"])
        self.error(409, self.decide, change)
        self.assertIn("周三", self.view()["current"]["decision"])
