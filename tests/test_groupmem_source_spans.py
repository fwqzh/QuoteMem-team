import unittest

from examples.groupmem_source_spans import SpanIndex, build_context, spans
from examples.groupmem_updates import TranscriptIndex


def message(node, content, reply=None):
    return {"msg_node": node, "timestamp": "2026-12-05T12:00:00", "content": content, "author": "Ari",
            "role": "release owner", "reply_to": reply}


class SourceSpansTest(unittest.TestCase):
    def setUp(self):
        self.transcript = TranscriptIndex({
            "release": [message("a", 'The checksum is 0.42. The Juniper launch is Friday. “Ready!”\n\nRecheck it.'),
                        message("b", "The fallback approach is offline replay.", "a")],
            "support": [message("c", "The reference is courier 8B.", None)],
        })

    def test_offsets_preserve_original_punctuation_and_quotes(self):
        item = self.transcript.by_node["a"]
        values = spans(item)
        self.assertEqual([part.quote for part in values[:2]],
                         ["The checksum is 0.42.", "The Juniper launch is Friday. “Ready!”\n\nRecheck it."])
        self.assertTrue(all(part.quote == item.text[part.start:part.end] for part in values))
        self.assertTrue(all(part.quote in part.render() for part in values))

    def test_sparse_and_semantic_candidates_keep_verbatim_sources_and_budget(self):
        evidence = SpanIndex(self.transcript)
        self.addCleanup(evidence.close)
        hits = evidence.retrieve('When is the "Juniper launch"?', "Ari", dense_nodes=("c",))
        self.assertEqual(hits[0].message.node, "a")
        self.assertIn("c", {span.message.node for span in hits})
        count = lambda pieces: sum(len(part.encode()) for part in pieces)
        packed = build_context(["known"], hits, count, 140)
        self.assertEqual(packed[0], "known")
        self.assertLessEqual(count(packed), 140)
        self.assertGreater(len(packed), 1)
        self.assertTrue(all(part in {value.render() for value in hits} for part in packed[1:]))


    def test_named_track_can_prioritize_a_date_from_an_adjacent_sentence(self):
        record = message("known", "The rescheduled Juniper handoff concerns the archive plan. It is expected for Friday morning.")
        archive = TranscriptIndex({"Operations": [record, message("other", "The rescheduled Juniper handoff is Monday.")]})
        index = SpanIndex(archive, {"known": "Intake Record Review", "other": "Fallback Review"})
        self.addCleanup(index.close)
        question = "When is the rescheduled Juniper handoff in Intake Record Review?"
        self.assertEqual(index.declared_tracks(question), ["intake record review"])
        matching = index.retrieve(question, "", alternate_queries=("rescheduled Juniper handoff",))
        self.assertEqual(matching[0].message.node, "known")
        combined = index.with_adjacent_spans(question, matching)
        self.assertTrue(any(span.message.node == "known" and "archive plan. It is expected for Friday" in span.quote
                            for span in combined))
        self.assertTrue(all(span.quote in span.message.text for span in combined))
