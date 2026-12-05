import unittest

from examples.groupmem_decision_timeline import DecisionTimeline, augment


def message(node, day, text, *, parent=None, phase="Pilot"):
    return {"msg_node": node, "timestamp": f"2026-08-{day:02d}T09:00:00", "author": "Sam", "role": "Lead",
            "content": text, "reply_to": parent, "phase_name": phase}


class DecisionTimelineTest(unittest.TestCase):
    def test_reply_inherits_earlier_subject_without_promoting_a_proposal(self):
        timeline = DecisionTimeline({"Room": [
            message("Msg_1", 1, "We agreed to sign the deployment registry with Alice."),
            message("Msg_2", 2, "Instead, Morgan takes over final approval.", parent="Msg_1"),
            message("Msg_3", 3, "We could switch to Jackie instead.", parent="Msg_2"),
            message("Msg_4", 4, "Rather than proceed, approval goes to Kim.", parent="Msg_2", phase="Separate Rollout"),
        ]})
        original = [timeline.transcript.by_node["Msg_1"].render(), "notes", "more notes"]
        question = "What is the current plan for the deployment registry in Pilot?"
        picked = timeline.retrieve(question, original)
        self.assertEqual([t.later.span.message.node for t in picked], ["Msg_2"])
        self.assertEqual(picked[0].earlier.span.message.node, "Msg_1")
        self.assertEqual(picked[0].link, "reply")
        self.assertEqual(timeline.events["Msg_3"].kind, "proposal")

    def test_does_not_report_an_unpacked_transition(self):
        timeline = DecisionTimeline({"Room": [
            message("Msg_1", 1, "We agreed to sign the deployment registry with Alice."),
            message("Msg_2", 2, "We agreed the schedule. Instead, Morgan takes over final approval.", parent="Msg_1"),
        ]})
        initial = [timeline.transcript.by_node["Msg_1"].render(), "first", "second"]
        query = "What is the current plan for the deployment registry in Pilot?"
        length = lambda evidence: len("\n\n".join(evidence))
        packed, changes = augment(timeline, query, initial, length, 5000)
        self.assertEqual(changes[0]["later"], "Msg_2")
        self.assertEqual(packed[:3], initial)
        self.assertIn("Morgan takes over final approval", packed[3])
        self.assertEqual(augment(timeline, query, initial, length, length(initial)), (initial, []))
