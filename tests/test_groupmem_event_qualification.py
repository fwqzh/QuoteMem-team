import unittest

from examples.groupmem_episode_index import EpisodeIndex
from examples.groupmem_event_qualification import EventQualification, LinkedEventQualification


def message(node, phase, body):
    return {"msg_node": node, "timestamp": "2026-12-10T10:00:00", "content": body,
            "author": "Sam", "role": "engineer", "phase_name": phase, "topic": "Gateway"}


class EventQualificationTest(unittest.TestCase):
    def setUp(self):
        archive = EpisodeIndex({"Platform": [
            message("relevant", "Schema Audit", "We approved the unknown fields for the v1 schema."),
            message("rival", "Vendor Drift", "We confirmed that the schema will hard reject late drift."),
            message("other_phase", "Gateway Escalation", "We approved the unknown fields for the v1 schema."),
            message("named", "Gateway Escalation", "For Schema Audit, we approved the unknown fields for v1."),
        ]}, declared=True)
        self.route = EventQualification(archive)

    def test_topic_overlap_does_not_establish_the_requested_subject(self):
        question = "What is the current approach for unknown fields in the v1 schema?"
        banks, strength = self.route.rank(question, [], ["rival", "relevant"])
        self.assertEqual(strength, 0)
        self.assertEqual(banks["missing_event"], ["relevant"])

    def test_out_of_phase_source_needs_an_explicit_scope_binding(self):
        question = "What is the current approach for unknown fields in the Schema Audit?"
        banks, _ = self.route.rank(question, [], ["other_phase", "named", "relevant"])
        self.assertEqual(banks["bound_event"], ["named", "relevant"])

    def test_equivalent_evidence_does_not_trigger_a_second_read(self):
        baseline = [{"node": "relevant", "body": "We approved the unknown fields for the v1 schema."}]
        question = "What is the current approach for unknown fields in the v1 schema?"
        banks, _ = self.route.rank(question, baseline, ["other_phase"])
        self.assertEqual(banks["bound_event"], ["other_phase"])
        self.assertEqual(banks["missing_event"], [])


class LinkedEventQualificationTest(unittest.TestCase):
    def test_named_document_uses_both_project_and_phase_in_the_original_link(self):
        archive = EpisodeIndex({"Platform Rollout": [
            message("right", "Schema Audit", "See https://docs.example/platform_rollout/schema_audit_spec."),
            message("other", "Schema Audit", "See https://docs.example/other_project/schema_audit_spec."),
        ]}, declared=True)
        route = LinkedEventQualification(archive)
        question = "What is the URL for the Schema Audit specification for Platform Rollout?"
        self.assertEqual(route.rank(question, [], ["other", "right"]), ["right"])
        visible = [{"node": "right", "body": archive.transcript.by_node["right"].text}]
        self.assertEqual(route.rank(question, visible, ["other"]), [])

    def test_referential_event_keeps_the_earlier_reply_present(self):
        parent = dict(message("parent", "Schema Audit", "Unknown fields are under review."),
                      timestamp="2026-12-09T10:00:00")
        child = dict(message("child", "Schema Audit", "The same rule applies after review."),
                     reply_to="parent")
        archive = EpisodeIndex({"Platform": [parent, child]}, declared=True)
        route = LinkedEventQualification(archive)
        question = "How were unknown fields handled in the Schema Audit?"
        self.assertEqual(route.rank(question, [], ["child"]), ["child", "parent"])
