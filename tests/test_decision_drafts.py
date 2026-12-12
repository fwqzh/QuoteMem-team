"""Decision discovery, private review, concurrent edits and source invalidation."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stdout
from io import StringIO
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

import httpx

from quotemem_team.decision_cues import extract, extract_import
from quotemem_team.human_review import review_handoffs
from test_handoff import HandoffFixture


class DecisionCueTest(unittest.TestCase):
    def test_extracts_source_words_and_ignores_ambiguous_roles(self):
        result = extract("【发布】我们决定周五上线，因为回归延期。由小梅负责，小陈复核。")
        self.assertEqual(result, ("发布", "决定：周五上线\n原因：回归延期\n负责人：小梅\n复核人：小陈", 0))
        self.assertEqual(extract("[api] We decided to ship Friday because QA needs time. Owner: Sam.")[1],
                         "决定：ship Friday\n原因：QA needs time\n负责人：Sam")
        self.assertEqual(extract("Confirmed: DataEng owns integration.")[1],
                         "决定：DataEng owns integration\n负责人：DataEng")
        self.assertNotIn("负责人", extract("Confirmed: @platform owns the API, and @infra owns tests.")[1])
        self.assertNotIn("负责人", extract("决定：周五发布。小赵公布。")[1])
        self.assertEqual(extract("决定：周五发布。", ["负责人：小梅", "收到", "复核人：小周"])[2], 1)
        self.assertIsNone(extract("决定：周五发布。", ["负责人：小梅", "负责人：小李"]))

    def test_questions_proposals_ambiguous_assignments_and_private_content(self):
        for message in ("建议延期", "最终决定周四上线吗？", "暂定周五发布", "最终决定：待定", "我们决定先考虑一下",
                        "我们决定下周发布，小李不负责。", "决定：周五发布，我来负责", "决定：周五发布。由小赵负责通知",
                        "决定：周五发布，负责人：小梅或小李", "Locked: we need a decision.", "Decision: who owns sign-off.",
                        "Need decision: reschedule?", "Decision: green or blue.", "Decision: ship April 6—no, 7.",
                        "We agreed to release if QA signs off", "Decision: ship. Owner: TBD", "决定：先用这个密码",
                        "Decision: post API_KEY=example", "决定：周五发布，是否可行", "决定：周五，原因：待确认"):
            with self.subTest(message=message):
                self.assertIsNone(extract_import(message))

    def test_only_one_unambiguous_decision_in_an_imported_report(self):
        status = "Weekly update\nLocked: use the signed release manifest.\nAny remaining blockers?"
        self.assertIsNone(extract(status))
        self.assertEqual(extract_import(status)[1], "决定：use the signed release manifest")
        self.assertIsNone(extract_import(status + "\nDecision: use the other build."))
        self.assertIsNone(extract_import(status + "\nCorrection: wait for QA."))


class DecisionDraftTest(HandoffFixture):
    room = {"room_id": "launch"}

    def batch(self, turns, request="chat-1"):
        payload = {"source_metadata_version": 1, "user_id": "launch", "session_id": "release",
                   "request_id": request, "messages": [
                       {"speaker": speaker, "role": role, "content": statement}
                       for speaker, role, statement in turns]}
        r = httpx.post(self.url + "/add", headers={"Authorization": "Bearer " + self.alice.token}, json=payload)
        self.assertEqual(r.status_code, 200, r.text)

    def pending(self, client=None):
        return (client or self.alice).post("handoffs/drafts/list", self.room)["items"]

    def capture(self, statement, client=None):
        args = {**self.room, "text": statement}
        return (client or self.alice).post("handoffs/capture", args)["draft_id"]

    def decide(self, ref, action="confirm", *, client=None, **extras):
        return (client or self.alice).post(f"handoffs/drafts/{ref}/{action}", {**self.room, **extras})

    def error(self, code, method, *args, **kwargs):
        with self.assertRaises(HTTPError) as exc:
            method(*args, **kwargs)
        self.assertEqual(exc.exception.code, code)
        exc.exception.close()

    def test_multi_speaker_import_review_then_withdraw_support(self):
        turns = [("张", "user", "建议周四发"), ("王", "user", "【gateway】最终决定周五上线。"),
                 ("陈", "user", "因为回归延期。"), ("李", "user", "小梅负责，小陈复核。"),
                 ("Bot", "assistant", "决定：立刻上线。"), ("孙", "user", "备份：小林")]
        self.batch(turns)
        self.batch(turns)
        self.assertIsNone(self.view()["current"])
        self.assertFalse(self.pending(self.bob))
        self.error(404, self.pending, self.eve)
        draft, = self.pending()
        self.assertEqual([r["speaker"] for r in draft["sources"]], ["王", "陈", "李"])
        ref = draft["draft_id"]
        self.error(404, self.decide, ref, client=self.bob)
        self.error(422, self.decide, ref, record="决定：伪造内容")
        self.assertEqual(self.decide(ref), self.decide(ref))
        self.assertFalse(self.pending())
        handoff = self.view()
        self.assertEqual(handoff["current"]["reason"], "回归延期")
        self.assertEqual(handoff["current"]["evidence"]["quote"], turns[1][2])
        self.assertIsNone(handoff["current"]["responsibility"]["backup"])
        self.assertEqual(handoff["current"]["responsibility"]["reviewer"], "小陈")
        self.assertEqual([r["speaker"] for r in handoff["support"]], ["王", "陈", "李"])
        vid = handoff["current"]["revision_id"]
        context = self.bob.post("contexts", {**self.room, "query": "小梅", "shared_only": True})
        hit = next(i for i in context["items"] if i["revision_id"] == vid)
        self.assertEqual(hit["responsibility"]["owner"], "小梅")
        reason = next(r for r in handoff["support"] if r["speaker"] == "陈")
        self.alice.post(f"evidence/{reason['evidence_id']}/withdraw", {})
        self.assertIsNone(self.view()["current"])
        self.assertNotIn(vid, self.bob.post(f"contexts/{context['context_id']}/refresh", {"generation": 1})["order"])

    def test_private_message_hidden_until_confirmation_and_dismissal_is_durable(self):
        line = "[gateway] We decided to ship Friday. Owner: Alice"
        call = {"name": "memory_handoff_capture", "arguments": {**self.room, "text": line}}
        draft = self.bob.call(call)["structuredContent"]["draft_id"]
        self.assertEqual(draft, self.capture(line, self.bob))
        self.assertFalse(self.pending())  # Even the workspace administrator cannot approve it.
        self.error(404, self.decide, draft)
        self.assertFalse(self.view()["current"])
        self.assertFalse(self.alice.post("contexts", {**self.room, "query": "Friday", "shared_only": True})["items"])
        self.assertEqual(self.decide(draft, "dismiss", client=self.bob)["state"], "dismissed")
        self.assertIsNone(self.capture(line, self.bob))
        self.error(409, self.decide, draft, client=self.bob)
        with self.store.transaction() as db:
            self.assertIsNone(db.execute("SELECT private_text FROM handoff_drafts WHERE id=?", (draft,)).fetchone()[0])
            self.assertEqual(db.execute("SELECT count(*) FROM evidence").fetchone()[0], 0)

    def test_source_withdrawn_while_draft_open(self):
        self.batch([("Li", "user", "【gateway】决定：网关周三发布。")])
        draft, = self.pending()
        note = self.bob.post("states", {**self.room, "speaker": "Li"})["states"][0]["current"]
        self.alice.post(f"evidence/{note['evidence']['id']}/withdraw", {})
        self.assertEqual(self.pending(), [{"draft_id": draft["draft_id"], "blocked": "draft_evidence_changed"}])
        self.error(409, self.decide, draft["draft_id"])
        self.assertFalse(self.view()["current"])
        self.decide(draft["draft_id"], "dismiss")

    def test_reviewed_changes_are_atomic_and_cannot_overwrite_concurrent_decisions(self):
        first = self.capture("[gateway] Decision: Thursday. Owner: Lee")
        with ThreadPoolExecutor(2) as pool:
            responses = list(pool.map(self.decide, [first, first]))
        self.assertEqual(responses[0], responses[1])
        update = self.capture("[gateway] Decision: Friday. Owner: May")
        conflict = self.capture("[gateway] Decision: Saturday. Owner: Mark")
        self.assertIn("Thursday", self.pending()[0]["previous"])
        self.decide(update)
        self.error(409, self.decide, conflict)
        self.assertEqual(self.pending()[0]["blocked"], "revision_conflict")
        self.assertEqual(self.view()["current"]["decision"], "Friday")
        self.assertEqual(len(self.view()["history"]), 1)
        self.assertEqual(self.view()["history"][0]["responsibility"]["owner"], "Lee")
        foreign = self.capture("[gateway] Decision: Tuesday", self.bob)
        self.error(409, self.decide, foreign, client=self.bob)
        self.assertEqual(self.view()["current"]["decision"], "Friday")

    def test_rechecks_membership_and_managed_room_policy(self):
        self.alice.post("rooms", {"room_id": "locked", "position": {"purpose": "Review"}})
        self.error(409, self.alice.post, "handoffs/capture", {"room_id": "locked", "text": "Decision: Friday"})
        ref = self.capture("决定：本周上线", self.bob)
        self.error(404, self.decide, ref, client=self.bob, room_id="team")
        self.alice.post("rooms/launch/members", {"role": "remove", "principal": "bob"})
        self.error(404, self.decide, ref, client=self.bob)
        self.error(404, self.pending, self.bob)

    def test_terminal_review_shows_source_and_skips_by_default(self):
        self.capture("【gateway】最终决定周五发布。")
        args = SimpleNamespace(room="launch", url=self.url, workspace="demo", ca_file=None)
        output = StringIO()
        with (patch("sys.stdin.isatty", return_value=True),
              patch("getpass.getpass", return_value=self.alice.token),
              patch("builtins.input", side_effect=["", "confirm"]), redirect_stdout(output)):
            review_handoffs(args)
            self.assertFalse(self.view()["current"])
            review_handoffs(args)
        self.assertIn("最终决定周五发布", output.getvalue())
        self.assertNotIn(self.alice.token, output.getvalue())
        self.assertEqual(self.view()["current"]["decision"], "周五发布")
