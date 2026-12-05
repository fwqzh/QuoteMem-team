import json
import unittest

from examples.groupmem_evidence_supplement import EvidencePacket, append_evidence, verified_excerpts
from examples.groupmem_updates import TranscriptIndex


def record(node, day, text):
    return {"msg_node": node, "timestamp": f"2026-06-{day:02d}T09:00:00", "author": "Ana",
            "role": "Engineer", "content": text}


class EvidenceSupplementTest(unittest.TestCase):
    def test_verification_uses_the_exact_packet_and_source_offsets(self):
        source = TranscriptIndex({"release": [
            record("Msg_1", 1, "We need signoff before announcing the release."),
            record("Msg_2", 2, "Wednesday is reserved for validation."),
        ]}).by_node
        packet = EvidencePacket((source["Msg_1"],), "Release")
        result = verified_excerpts(json.dumps({"quotes": [
            {"id": "Msg_2", "quote": "Wednesday is reserved for validation."},
            {"id": "Msg_1", "quote": "We need signoff after announcing the release."},
            {"id": "Msg_1", "quote": "signoff before announcing"},
            {"id": "Msg_1", "quote": "need signoff before announcing the release."},
        ]}), packet)
        self.assertEqual([(r.message.node, r.quote, r.start) for r in result],
                         [("Msg_1", "signoff before announcing", 8)])
        self.assertIsNone(verified_excerpts("{}", packet))
        self.assertEqual(verified_excerpts('{"quotes":[]}', packet), [])

    def test_selection_preserves_every_passage_and_rejects_duplicate_evidence(self):
        source = TranscriptIndex({"release": [
            record("Msg_1", 1, "We need signoff before announcing the release."),
            record("Msg_2", 2, "Wednesday is reserved for validation."),
        ]}).by_node
        packet = EvidencePacket(tuple(source.values()), "Release")
        spans = verified_excerpts(json.dumps({"quotes": [
            {"id": row.node, "quote": row.text} for row in packet.messages
        ]}), packet)
        baseline = ["We need signoff before announcing the release.", "The validation team owns review."]
        selected = '{"add":["Msg_3","Msg_1","Msg_2","Msg_2"]}'
        count = lambda parts: len("\n".join(parts))
        evidence, nodes = append_evidence(baseline, spans, selected, count, cap=300)
        self.assertEqual(evidence[:len(baseline)], baseline)
        self.assertEqual(nodes, ["Msg_2"])
        self.assertEqual(append_evidence(baseline, spans, selected, count, cap=count(baseline)), (baseline, []))
        self.assertIsNone(append_evidence(baseline, spans, "{}", count, cap=300))
