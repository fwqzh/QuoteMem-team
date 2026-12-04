"""Deterministic tests for pure-text routing and the source-grounded layer."""

import json
import re
import unittest
from datetime import datetime, timedelta

from examples import understand
from examples.memory_ingest import (extract_events, ingest_dialogue, is_verbatim,
                                    link_supersessions, verify_records)
from examples.memory_router import (filter_active, select_records, superseded_ids,
                                    verification_gate)
from examples.memory_store import MAX_QUOTE_CHARS, MemoryRecord, MemoryStore
from examples.memory_synthesize import (append_records, compose_context,
                                        format_memory_block, provenance_summary)


def message(index, speaker, text, when="2025-01-01 09:00:00"):
    return {"speaker": speaker, "time": when, "message_index": index, "dialogue": text}


def dialogue(*messages):
    return [{"date": "2025-01-01", "dialogues": {"Group 1": list(messages)}}]


def record(kind, text, *, source="Group 1", when=None, speaker="Alice", **kwargs):
    return MemoryRecord(kind=kind, text=text, source=source,
                        timestamp=when or datetime(2025, 1, 1, 9, 0), speaker=speaker,
                        **kwargs)


class PureTextRoutingTest(unittest.TestCase):
    TEXT = "What is the current policy for the audit workflow?"

    def variant(self, identifier, options=None, gold="SECRET"):
        return {"id": identifier, "Q": self.TEXT, "A": gold, "options": options}

    def test_classification_ignores_id_options_and_gold(self):
        rows = [
            self.variant("F_TP_Top01_001", {"A": "alpha", "B": "beta"}, "SECRET-1"),
            self.variant("F_Style_Top01_002", {"A": "gamma"}, "SECRET-2"),
            self.variant("F_U_Top01_003", None, "SECRET-3"),
            {"id": "NO_CATEGORY", "Q": self.TEXT},
        ]
        self.assertEqual({understand.classify(row) for row in rows}, {"policy"})
        self.assertEqual({tuple(understand.entities(row)) for row in rows}, {()})
        self.assertEqual(understand.asker({"id": "X", "Q": "I (Alice) need a note"}), "Alice")

    def test_temporal_workday_and_persona_are_text_only(self):
        self.assertEqual(understand.classify(
            {"id": "F_U_1", "Q": "The estimate is measured in person-days."}), "temporal")
        self.assertEqual(understand.classify(
            {"id": "F_TP_1", "Q": "Please help me draft a group message."}), "persona")
        self.assertEqual(understand.classify(
            {"id": "F_TP_1", "Q": "Where is the cafeteria?"}), "lookup")


class MemoryRecordTest(unittest.TestCase):
    def test_record_requires_a_verbatim_quote_and_provenance(self):
        with self.assertRaisesRegex(ValueError, "exceeds"):
            record("event", "x" * (MAX_QUOTE_CHARS + 1))
        with self.assertRaisesRegex(ValueError, "source"):
            record("event", "quote", source="")
        with self.assertRaisesRegex(ValueError, "speaker"):
            record("event", "quote", speaker="")
        with self.assertRaisesRegex(ValueError, "timestamp"):
            record("event", "quote", when="not-a-date")
        with self.assertRaisesRegex(ValueError, "unknown memory kind"):
            record("rumor", "quote")
        self.assertEqual(record("event", "x" * MAX_QUOTE_CHARS).text, "x" * MAX_QUOTE_CHARS)

    def test_store_indexes_are_stable_and_deduplicated(self):
        item = record("event", "[Orion] completed", artifact="Orion", action="complete")
        store = MemoryStore()
        self.assertTrue(store.add(item))
        self.assertFalse(store.add(item))
        self.assertEqual(store.of_kind("event"), [item])
        self.assertEqual(store.for_artifact("orion"), [item])
        self.assertEqual(store.with_word("orion"), [item])
        self.assertEqual(store.stats()["total"], 1)
        self.assertEqual(store.sample("event"), [item])


class IngestTest(unittest.TestCase):
    def test_extracts_four_kinds_and_every_quote_is_verbatim(self):
        corpus = dialogue(
            message(1, "Alice", "[Orion] completed the migration."),
            message(2, "Bob", "The policy must enforce the audit path."),
            message(3, "Cara", "That approach taught us to check orders first."),
            message(4, "Dan", "Ordinary chatter without a marker."),
        )
        result = ingest_dialogue(corpus)
        kinds = {item.kind for item in result.records}
        self.assertEqual(kinds, {"event", "decision", "lesson", "profile"})
        contents = [row["dialogue"] for row in corpus[0]["dialogues"]["Group 1"]]
        for item in result.records:
            self.assertTrue(any(item.text in content for content in contents), item.text)
            self.assertLessEqual(len(item.text), MAX_QUOTE_CHARS)
        self.assertEqual(result.stats["kept"], len(result.records))

    def test_long_source_quote_keeps_the_marker_and_stays_bounded(self):
        long_text = "x" * 400 + " [Orion] completed the migration " + "y" * 400
        events = extract_events(
            [{"speaker": "Alice", "channel": "Group 1", "timestamp": "2025-01-01 09:00:00",
              "content": long_text}], ["Alice"])
        self.assertEqual(len(events), 1)
        quote = events[0].text
        self.assertLessEqual(len(quote), MAX_QUOTE_CHARS)
        self.assertIn("completed", quote)
        self.assertIn(quote, long_text)

    def test_profiles_keep_only_the_latest_six_own_messages(self):
        corpus = dialogue(*[message(index, "Alice", f"Alice own {index}",
                                    when=f"2025-01-01 09:{index:02d}:00")
                            for index in range(8)])
        result = ingest_dialogue(corpus)
        profiles = [item for item in result.records if item.kind == "profile"]
        self.assertEqual([item.text for item in profiles],
                         [f"Alice own {index}" for index in range(2, 8)])

    def test_ingest_links_only_explicit_same_scope_retractions(self):
        corpus = dialogue(
            message(1, "Alice", "[Audit Workflow] policy must use the old process.",
                    when="2025-01-01 09:00:00"),
            message(2, "Bob", "[Audit Workflow] final decision: replace the old process.",
                    when="2025-01-01 09:01:00"),
            message(3, "Cara", "[Audit Workflow] policy maybe should replace the new process later.",
                    when="2025-01-01 09:02:00"),
        )
        result = ingest_dialogue(corpus)
        decisions = [item for item in result.records if item.kind == "decision"]
        self.assertEqual(len(decisions), 3)
        linked = [item for item in decisions if item.supersedes]
        self.assertEqual(len(linked), 1)
        self.assertEqual(linked[0].text, decisions[1].text)
        self.assertFalse(decisions[2].supersedes)

        retraction_only = ingest_dialogue(dialogue(
            message(1, "Alice", "We no longer use the old workflow.")))
        self.assertEqual([item.kind for item in retraction_only.records],
                         ["decision", "profile"])

    def test_injected_verifier_batches_at_fifteen_and_fails_closed(self):
        corpus = dialogue(*[message(index, f"Alice{index}", f"own message {index}",
                                    when=f"2025-01-01 09:{index:02d}:00")
                            for index in range(20)])
        batches = []

        def verifier(items):
            batches.append(len(items))
            return [index % 2 == 0 for index in range(len(items))]

        result = ingest_dialogue(corpus, verifier=verifier, batch_size=15)
        self.assertEqual(batches, [15, 5])
        self.assertEqual(len(result.records), 11)

        def malformed(items):
            return {"unexpected": True}

        failed = ingest_dialogue(corpus, verifier=malformed, batch_size=15)
        self.assertEqual(failed.records, ())
        self.assertEqual(failed.stats["kept"], 0)


class RouterAndSynthesisTest(unittest.TestCase):
    def test_explicit_same_scope_supersession_is_filtered_but_tentative_is_not(self):
        base = datetime(2025, 1, 1, 9, 0)
        old = record("decision", "Use policy X for audit.", when=base,
                     scope="audit policy", commitment="committed")
        new = record("decision", "Policy X is no longer used; replace it with policy Y.",
                     when=base + timedelta(days=1), scope="audit policy",
                     commitment="committed")
        maybe = record("decision", "Maybe we replace policy Y next week.",
                       when=base + timedelta(days=2), scope="audit policy",
                       commitment="tentative")
        self.assertEqual(superseded_ids([old, new, maybe]), {old.record_id})
        active = filter_active([old, new, maybe])
        self.assertEqual([item.text for item in active], [new.text, maybe.text])

    def test_select_records_is_intent_scoped_grounded_and_stable(self):
        base = datetime(2025, 1, 1, 9, 0)
        old = record("decision", "Use policy X for audit.", when=base,
                     scope="audit policy", commitment="committed")
        new = record("decision", "Policy X is no longer used; replace it with policy Y.",
                     when=base + timedelta(days=1), scope="audit policy",
                     commitment="committed")
        event = record("event", "[Orion] completed", artifact="Orion", action="complete")
        store = MemoryStore()
        store.add_all([old, new, event])
        selected = select_records(store, {"Q": "What is the current audit policy?"},
                                  source_lookup={r.record_id: r.text for r in (old, new, event)})
        self.assertEqual([item.text for item in selected], [new.text])
        self.assertEqual(select_records(store, {"Q": "Who owns Orion?"}), [])

    def test_non_verbatim_record_fails_closed(self):
        fake = record("decision", "A quote that is not in the source.", scope="audit",
                      commitment="committed")
        self.assertEqual(append_records(["window"], [fake], 4096,
                                        source_lookup={"Group 1": "different source"}), ["window"])
        result = compose_context(["window"], [fake], {"Q": "What is the policy?"}, 4096,
                                 source_lookup={"Group 1": "different source"})
        self.assertEqual(result.passages, ("window",))
        self.assertEqual(result.provenance, ())

    def test_append_keeps_window_first_and_respects_utf8_budget(self):
        item = record("decision", "The policy must enforce audit.", scope="audit",
                      commitment="committed")
        passages = ["记忆" * 10, "second window"]
        merged = append_records(passages, [item], 400, source_lookup={item.record_id: item.text})
        self.assertLessEqual(len("\n\n".join(merged).encode("utf-8")), 400)
        self.assertIn(item.text, merged[-1])
        self.assertNotIn("\ufffd", "\n".join(merged))
        self.assertEqual(merged[0], passages[0])

    def test_tiny_budget_falls_back_to_window_not_memory(self):
        item = record("decision", "The policy must enforce audit.", scope="audit",
                      commitment="committed")
        self.assertEqual(append_records(["window"], [item], 5), [])

    def test_ungrounded_or_proposed_update_cannot_hide_grounded_decision(self):
        base = datetime(2025, 1, 1, 9, 0)
        old = record("decision", "Policy X is valid.", when=base, scope="audit",
                     commitment="committed")
        draft = record("decision", "We should replace Policy X.", when=base + timedelta(days=1),
                       scope="audit", commitment="proposal")
        false = record("decision", "We agreed to revoke Policy X.", when=base + timedelta(days=2),
                       scope="audit", commitment="committed")
        self.assertEqual(filter_active([old, draft]), [old, draft])
        store = MemoryStore()
        store.add_all([old, false])
        self.assertEqual(select_records(store, "What is the current policy?",
                                        source_lookup={old.record_id: old.text}), [old])
        result = compose_context([old.text], [old], "current policy", 4096)
        self.assertFalse(result.appended)
        self.assertEqual(result.provenance, ())

    def test_budget_failure_restores_all_plain_passages(self):
        item = record("decision", "x" * 290)
        passages = ["window one", "window two"]
        self.assertEqual(append_records(passages, [item], 50,
                                        source_lookup={item.record_id: item.text}), passages)

    def test_provenance_summary_is_bounded(self):
        item = record("decision", "x" * 200)
        summary = provenance_summary([item])[0]
        self.assertEqual(summary["excerpt"], "x" * 80)
        self.assertEqual(set(summary), {"kind", "timestamp", "source", "speaker", "excerpt"})

    def test_verification_gate_requires_two_supporting_records(self):
        one = record("event", "[Orion] completed", artifact="Orion", action="complete")
        two = record("event", "[Orion] delivered", artifact="Orion", action="complete")
        lone = record("event", "[Lyra] started", artifact="Lyra", action="start")
        self.assertEqual(verification_gate([one, lone]), [])
        self.assertEqual(verification_gate([one, two, lone]), [one, two])


class InvarianceEndToEndTest(unittest.TestCase):
    """Same question text must yield the same route/context under different IDs."""

    def test_style_bundle_ignores_id_category_options_and_gold(self):
        from examples import style_profiles
        import hashlib
        text = "I (Alice Smith) need to draft a group message about Orion."
        alice = [{"speaker": "Alice Smith", "time": f"2025-01-01 09:0{index}:00",
                  "message_index": index + 1, "dialogue": f"Alice own {index}"}
                 for index in range(3)]
        dialogue = [{"date": "2025-01-01", "dialogues": {"Group 1": alice}}]
        dialogue_bytes = json.dumps(dialogue).encode()
        contexts = {}
        for identifier, options, gold in (("P_Style_Top01_001", {"A": "x"}, "G1"),
                                           ("F_UNRELATED_999", None, "G2")):
            questions = [{"id": identifier, "Q": text, "A": gold, "options": options}]
            qa_bytes = json.dumps(questions, ensure_ascii=False, indent=1).encode()
            baseline = {"qa_sha256": hashlib.sha256(qa_bytes).hexdigest(),
                        "dialogue_sha256": hashlib.sha256(dialogue_bytes).hexdigest(),
                        "questions": 1, "reader_bytes": 4000,
                        "export_arm": "window_neighbors",
                        "contexts": {identifier: ["baseline window"]}}
            _, bundle = style_profiles.build_bundle(qa_bytes, dialogue_bytes, baseline, None)
            contexts[identifier] = bundle["contexts"][identifier]
        self.assertEqual(list(contexts.values())[0], list(contexts.values())[1])


if __name__ == "__main__":
    unittest.main()
