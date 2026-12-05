import json
import unittest

from examples.groupmem_conversation_windows import WindowIndex, parse, update_ledger


def record(number, date, content, phase="API Rollout", speaker="User_1"):
    return {"msg_node": f"Msg_{number}", "timestamp": f"2026-07-{date:02}T09:00:00", "author": speaker,
            "role": "Engineer", "content": content, "phase_name": phase}


class ConversationWindowTest(unittest.TestCase):
    def setUp(self):
        self.transcript = {
            "Project": [
                record(1, 1, "Early proposal: use Monday for the migration."),
                record(2, 2, "Confirmed: migration on Wednesday.", speaker="User_2"),
                record(3, 3, "A similar migration was proposed for Friday.", phase="Legacy Reports"),
            ]
        }

    def test_named_phase_is_ranked_and_windows_keep_original_order(self):
        index = WindowIndex(self.transcript, len, budget=110, overlap=0)
        windows = index.retrieve("What is the current migration decision in API Rollout?", "User_1", [], limit=2)
        self.assertEqual([e.phase for e in windows], ["API Rollout", "API Rollout"])
        self.assertEqual([[m.node for m in e.messages] for e in windows], [["Msg_1"], ["Msg_2"]])
        self.assertEqual(index.render(windows[0], excluded={"Msg_1"}), ("", ()))

    def test_ledger_rejects_hidden_or_reworded_quotes_and_keeps_time_and_speaker(self):
        index = WindowIndex(self.transcript, len, budget=110, overlap=0)
        windows = index.retrieve("What is the current migration decision in API Rollout?", "User_1", [], limit=2)
        inspected = []

        def call(step, system, prompt):
            inspected.append(prompt)
            if step == 0:
                rows = [{"id": "Msg_1", "kind": "proposed", "quote": "use Monday for the migration"},
                        {"id": "Msg_2", "kind": "confirmed", "quote": "migration on Wednesday"}]
                return json.dumps({"retain": [], "observations": rows})
            rows = [{"id": "Msg_2", "kind": "confirmed", "quote": "migration on Wednesday"},
                    {"id": "Msg_2", "kind": "changed", "quote": "migration on Friday"}]
            return json.dumps({"retain": ["Msg_1"], "observations": rows})

        quotes, kept, stats = update_ledger(index, windows, "When is migration?", "User_1", call)
        self.assertEqual([(r.node, r.kind) for r in kept], [("Msg_1", "proposed"), ("Msg_2", "confirmed")])
        self.assertIn("2026-07-01T09:00:00 | User_1", inspected[1])
        self.assertIn("Wednesday", quotes[-1])
        self.assertEqual(stats["valid_steps"], 2)
        self.assertIsNone(parse("{\"retain\":\"\"}", {}, {}))
