"""Opt-in semantic discovery, independent of paid providers or benchmark files."""

import json
import unittest
from unittest.mock import Mock, patch
from urllib.error import HTTPError

import httpx

from quotemem_team import decision_semantics as ds
from quotemem_team.__main__ import handler
from quotemem_team.store import Problem
from test_handoff import HandoffFixture


def reply(**values):
    return {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(values)}}]}


class ExtractionTest(unittest.TestCase):
    def test_two_rounds_and_literal_fields_only(self):
        model = ds.DecisionModel(ds.BASE, ds.MODEL, "fixture")
        text = "【支付】本周开始改用异步回调，由小周负责。"
        first = reply(items=[{"i": 0, "kind": "change", "decision": "改用异步回调，由小周负责",
                              "owner": "小周", "reason": "猜测", "key": "恶意覆盖"},
                             {"i": 1, "kind": "decision", "decision": "改用异步回调"}])
        second = reply(keep=[{"i": 0, "kind": "decision", "owner": True, "reason": True}])
        with patch.object(model, "complete", side_effect=[first, second]) as remote:
            results = model([(text, None), ("团队决定继续等待结果", None)])
        self.assertEqual(remote.call_count, 2)
        self.assertEqual(list(results), [0])
        self.assertEqual(results[0]["kind"], "decision")
        self.assertEqual(ds.render(results[0], text), ("支付", "决定：改用异步回调，由小周负责\n负责人：小周", 0))
        self.assertNotIn("小周", json.dumps(results, ensure_ascii=False))

    def test_filters_context_not_just_selected_words(self):
        for text in ("Could we switch? Need decision: ship Tuesday.", "Thought we agreed to ship Tuesday. Did that change?",
                     "If approved, ship Tuesday.", "We have not approved plans to ship Tuesday.",
                     "Please confirm the decision: ship Tuesday?", "Decision: ship Tuesday?"):
            with self.subTest(text=text):
                values = [(text, None)]
                spec = ds.locate({"kind": "decision", "decision": "ship Tuesday"}, text, None)
                self.assertFalse(ds.finalize(values, ds.screen(values, {0: spec})))
        text = "We locked the contract. Ops owns the next shift."
        spec = ds.locate({"kind": "decision", "decision": "locked the contract", "owner": "Ops"}, text, None)
        self.assertNotIn("owner", ds.finalize([(text, None)], {0: spec})[0])

    def test_invalid_ids_duplicates_reviewer_and_truncated_results(self):
        text = "We moved to monthly releases"
        item = {"i": 0, "kind": "change", "decision": text}
        self.assertEqual(ds.decode(reply(items=[item, item]), [(text, None)] * 2), {})
        self.assertEqual(ds.decode(reply(items=[dict(item, i=True)]), [(text, None)]), {})
        self.assertEqual(ds.review_decode(reply(keep=[dict(item, kind="consensus")]), {0: item}), {})
        self.assertEqual(ds.review_decode(reply(keep=[dict(item, i=10)]), {0: item}), {})
        model = ds.DecisionModel(ds.BASE, ds.MODEL, "fixture")
        broken = reply(items=[item])
        broken["choices"][0]["finish_reason"] = "length"
        with patch.object(model, "complete", return_value=broken), self.assertRaises(Problem) as exc:
            model([(text, None)])
        self.assertEqual(exc.exception.status, 502)

    def test_a_single_task_owner_does_not_own_the_entire_plan(self):
        for text in ("Finance owns approvals, QA validates changes", "Ops signs first; QA owns review"):
            name = "Finance" if text.startswith("Finance") else "QA"
            spec = ds.locate({"kind": "decision", "decision": text, "owner": name}, text, None)
            self.assertIn("owner", spec)
            self.assertNotIn("owner", ds.finalize([(text, None)], {0: spec})[0])
        self.assertFalse(ds.eligible("We moved to Friday. Do not share."))


class DiscoveryTest(HandoffFixture):
    room = {"room_id": "launch"}
    target = "[gateway] Release moved to Friday. Ops owns smoke tests."

    def enable(self, model):
        self.server.RequestHandlerClass = handler(self.store, compat_workspace="demo", decision_room="launch",
                                                  decision_model=model)

    def send(self, turns, key="batch", session="gateway", member=None):
        payload = {"source_metadata_version": 1, "user_id": "launch", "session_id": session,
                   "request_id": key, "messages": [{"speaker": who, "role": role, "content": line}
                                                  for who, role, line in turns]}
        r = httpx.post(self.url + "/add", headers={"Authorization": "Bearer " + (member or self.alice).token},
                       json=payload)
        self.assertEqual(r.status_code, 200, r.text)

    def scan(self, client=None, **extra):
        return (client or self.alice).post("handoffs/discover", {**self.room, **extra})

    def pending(self, client=None):
        return (client or self.alice).post("handoffs/drafts/list", self.room)["items"]

    def error(self, code, fn, *args, **kwargs):
        with self.assertRaises(HTTPError) as exc:
            fn(*args, **kwargs)
        self.assertEqual(exc.exception.code, code)
        exc.exception.close()

    def test_disabled_scoping_explicit_review_and_retry(self):
        self.error(404, self.scan)
        model = Mock(side_effect=[Problem(502, "failed"), {0: {"kind": "change", "decision": [10, 33]}}])
        self.enable(model)
        self.assertTrue(self.alice.post("handoffs/drafts/list", self.room)["discovery_enabled"])
        self.error(404, self.scan, room_id="other")
        self.error(404, self.scan, self.eve)
        self.error(422, self.scan, messages=["injection"])
        self.send([("Tim", "user", "We moved to the third office")], member=self.bob)
        self.send([("Joe", "user", "private previous channel")], key="prior", session="different")
        self.send([("A", "user", "Release moved to Sunday. api_key=12345"),
                   ("B", "assistant", "Internal change: do not send"), ("C", "user", self.target)])
        model.assert_not_called()
        self.error(502, self.scan)
        self.assertEqual(self.scan()["drafted"], 1)
        model.assert_called_with([(self.target, None)])
        self.assertEqual(self.scan()["scanned"], 0)
        self.assertEqual(model.call_count, 2)
        self.assertFalse(self.pending(self.bob))
        draft, = self.pending()
        self.assertEqual(draft["discovery_kind"], "change")
        self.assertIsNone(self.view()["current"])
        with self.store.transaction() as db:
            spec = db.execute("SELECT spec FROM handoff_semantics").fetchone()[0]
            self.assertNotIn("Friday", spec)
        self.alice.post("handoffs/drafts/" + draft["draft_id"] + "/confirm", self.room)
        self.assertEqual(self.view()["current"]["decision"], "Release moved to Friday")

    def test_two_speakers_across_batches_and_both_sources_required(self):
        prior = "Ship the gateway on Friday"
        vote = "[gateway] That works for us."
        model = ds.DecisionModel(ds.BASE, ds.MODEL, "fixture")
        self.enable(model)
        self.send([("A", "user", prior)])
        self.assertEqual(self.scan()["evaluated"], 0)
        self.send([("B", "user", vote)], key="next")
        extraction = reply(items=[{"i": 0, "kind": "consensus", "decision": prior, "acceptance": "That works for us"}])
        with patch.object(model, "complete", side_effect=[extraction, reply(keep=[{"i": 0, "kind": "consensus"}])]):
            self.assertEqual(self.scan()["drafted"], 1)
        draft, = self.pending()
        self.assertEqual([s["speaker"] for s in draft["sources"]], ["B", "A"])
        self.alice.post("handoffs/drafts/" + draft["draft_id"] + "/confirm", self.room)
        view = self.view()
        self.assertEqual(view["current"]["decision"], prior)
        source = next(r for r in view["support"] if r["speaker"] == "A")
        self.alice.post(f"evidence/{source['evidence_id']}/withdraw", {})
        self.assertIsNone(self.view()["current"])

    def test_no_writer_lock_and_withdrawal_during_inference(self):
        def racing(windows):
            self.error(409, self.scan)
            self.alice.post("evidence/" + row["evidence_id"] + "/withdraw", {})
            return {0: {"kind": "change", "decision": [10, 33]}}

        self.enable(racing)
        self.send([("A", "user", self.target)])
        with self.store.transaction() as db:
            row = db.execute("SELECT evidence_id FROM versions").fetchone()
        self.assertEqual(self.scan()["invalidated"], 1)
        self.assertFalse(self.pending())

    def test_incremental_pages_skip_rule_drafts(self):
        model = Mock(return_value={})
        self.enable(model)
        self.send([("A", "user", "Decision: ship on Friday.")] +
                  [("A", "user", f"Launch {i} moved to Friday.") for i in range(ds.BATCH + 1)])
        first = self.scan()
        self.assertEqual(first["evaluated"], ds.BATCH)
        self.assertTrue(first["has_more"])
        self.assertFalse(self.scan()["has_more"])
        self.assertEqual(len(self.pending()), 1)
        self.assertEqual(len(model.call_args.args[0]), 1)
        self.assertEqual(self.scan()["evaluated"], 0)
        self.assertEqual(model.call_count, 2)

    def test_governance_stops_scan_and_does_not_advance_cursor(self):
        model = Mock(return_value={})
        self.enable(model)
        self.send([("A", "user", self.target)])
        with patch.object(self.store, "requires_intake", return_value=True):
            self.error(409, self.scan)
            self.assertNotIn("discovery_enabled", self.alice.post("handoffs/drafts/list", self.room))
        model.assert_not_called()
        self.assertEqual(self.scan()["evaluated"], 1)
