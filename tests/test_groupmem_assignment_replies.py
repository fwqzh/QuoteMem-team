from types import SimpleNamespace
import json
import unittest

from examples.groupmem_assignment_evidence import AssignmentEvidence
from examples.groupmem_assignment_replies import group_replies, verified_resolutions
from examples.groupmem_assignment_support import supports_assignment
from examples.groupmem_updates import TranscriptIndex


def message(number, text, parent=None):
    return {"msg_node": f"Msg_{number}", "author": f"User_{number}", "role": "operator",
            "timestamp": f"2026-01-01T{number:02d}:00:00+00:00", "content": text, "reply_to": parent}


class ReplyResolutionTests(unittest.TestCase):
    def setUp(self):
        source = TranscriptIndex({"room": [
            message(1, "Please name the CMMS intake owner."),
            message(2, "Morgan owns the intake.", "Msg_1"),
            message(3, "Could Priya take the intake?", "Msg_1"),
            message(4, "Please name the queue escalation owner."),
            message(5, "Rowan owns queue escalation.", "Msg_4"),
        ], "other-room": [message(6, "Casey owns the intake here.", "Msg_1")]})
        archive = SimpleNamespace(transcript=source, membership={node: row.channel for node, row in source.by_node.items()})
        self.groups = group_replies(AssignmentEvidence(archive))

    def test_accept_literal_holder_from_direct_same_scope_reply(self):
        self.assertEqual(len(self.groups), 2)
        self.assertEqual([r.message.node for r in self.groups[0].replies], ["Msg_2", "Msg_3"])
        reply = {"resolutions": [{"request": "R1", "source": "R1.1", "holder": "Morgan"}]}
        proposals, rejected = verified_resolutions(json.dumps(reply), self.groups)
        self.assertEqual((len(proposals), rejected), (1, 0))
        self.assertEqual(proposals[0].witness.quote, "Morgan owns the intake.")
        self.assertFalse(supports_assignment(proposals[0]))

    def test_support_requires_the_same_field_and_actual_ownership(self):
        valid = {"resolutions": [{"request": "R2", "source": "R2.1", "holder": "Rowan"}]}
        candidates, _ = verified_resolutions(json.dumps(valid), self.groups)
        self.assertTrue(supports_assignment(candidates[0]))
        transcript = TranscriptIndex({"room": [
            message(1, "Please name the CMMS intake owner."),
            message(2, "Morgan names the CMMS intake owner today.", "Msg_1"),
        ]})
        archive = SimpleNamespace(transcript=transcript, membership={node: r.channel for node, r in transcript.by_node.items()})
        groups = group_replies(AssignmentEvidence(archive))
        wrong = {"resolutions": [{"request": "R1", "source": "R1.1", "holder": "Morgan"}]}
        candidates, _ = verified_resolutions(json.dumps(wrong), groups)
        self.assertFalse(supports_assignment(candidates[0]))

    def test_a_reply_for_only_one_requested_responsibility_is_partial(self):
        transcript = TranscriptIndex({"room": [
            message(1, "Please name one owner for CMMS intake and dispatch validation."),
            message(2, "Morgan owns CMMS intake.", "Msg_1"),
        ]})
        archive = SimpleNamespace(transcript=transcript, membership={node: r.channel for node, r in transcript.by_node.items()})
        groups = group_replies(AssignmentEvidence(archive))
        reply = {"resolutions": [{"request": "R1", "source": "R1.1", "holder": "Morgan"}]}
        candidates, _ = verified_resolutions(json.dumps(reply), groups)
        self.assertFalse(supports_assignment(candidates[0]))

    def test_reject_cross_request_and_unconfirmed_reply(self):
        reply = {"resolutions": [{"request": "R1", "source": "R2.1", "holder": "Rowan"},
                                 {"request": "R1", "source": "R1.2", "holder": "Priya"}]}
        self.assertEqual(verified_resolutions(json.dumps(reply), self.groups), ((), 2))

    def test_reject_invented_and_partial_holders(self):
        reply = {"resolutions": [{"request": "R1", "source": "R1.1", "holder": "Casey"},
                                 {"request": "R1", "source": "R1.1", "holder": "Morg"}]}
        self.assertEqual(verified_resolutions(json.dumps(reply), self.groups), ((), 2))
