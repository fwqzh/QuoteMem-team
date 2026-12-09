from types import SimpleNamespace
import unittest

from examples.groupmem_assignment_evidence import AssignmentEvidence, assignments
from examples.groupmem_updates import TranscriptIndex


def message(number, content, *, parent=None, hours=None):
    return {
        "msg_node": f"Msg_{number}", "author": f"User_{number}", "role": "operator",
        "timestamp": f"2026-01-01T{hours if hours is not None else number:02d}:00:00+00:00",
        "content": content, "reply_to": parent,
    }


class AssignmentEvidenceTests(unittest.TestCase):
    def test_two_clauses_keep_holder_and_unfilled_role_separate(self):
        index = TranscriptIndex({
            "operations": [message(1, "Priya owns Lines 3 and 5, Ops names the noon CMMS owner today.")]
        })
        found = list(assignments(index.by_node["Msg_1"]))
        self.assertEqual([(row.field, row.holder) for row in found],
                         [("Lines 3 and 5", "Priya"), ("noon CMMS owner", "")])
        self.assertEqual(found[1].span.quote, "Ops names the noon CMMS owner today.")

    def test_a_proposal_or_unknown_holder_is_not_an_assignment(self):
        index = TranscriptIndex({"operations": [
            message(1, "Could Priya own the noon CMMS export?"),
            message(2, "The noon CMMS owner is still unknown."),
            message(3, "The noon CMMS owner is needed."),
        ]})
        claims = [row for original in index.by_node.values() for row in assignments(original)]
        self.assertEqual([(row.field, row.holder) for row in claims], [("noon CMMS owner", "")])

    def test_response_requires_same_scope_field_direct_reply_and_later_time(self):
        transcript = TranscriptIndex({"operations": [
            message(1, "Ops names the noon CMMS owner today."),
            message(2, "The noon CMMS owner is Morgan.", parent="Msg_1"),
            message(3, "The CMMS export owner is Priya.", parent="Msg_1"),
            message(4, "The noon CMMS owner is Rowan.", parent="Msg_1", hours=0),
            message(5, "The noon CMMS owner is Alex."),
        ], "outside": [message(6, "The noon CMMS owner is Casey.", parent="Msg_1")]})
        archive = SimpleNamespace(transcript=transcript, membership={node: source.channel for node, source in transcript.by_node.items()})
        records = AssignmentEvidence(archive)
        request = records.records[records.by_message["Msg_1"][0]]
        self.assertEqual([(row.span.message.node, row.holder) for row in records.response(request)], [("Msg_2", "Morgan")])
