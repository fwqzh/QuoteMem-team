import json
import unittest

from examples.groupmem_archive_agent import ArchiveSession, research
from examples.groupmem_updates import TranscriptIndex


def message(node, day, author, text, parent=None):
    return {"msg_node": node, "timestamp": f"2026-12-{day:02d}T10:00:00", "author": author,
            "role": "coordinator", "content": text, "reply_to": parent}


class ArchiveAgentTest(unittest.TestCase):
    def setUp(self):
        self.index = TranscriptIndex({
            "release": [message("msg1", 1, "Mara", "The west pilot opens on Thursday."),
                        message("msg2", 2, "Mara", "Approved a Monday opening for the west pilot.", "msg1")],
            "other": [message("msg3", 2, "Ravi", "Our west pilot is unrelated to the release.")],
        })

    def test_archive_uses_explicit_scope_and_only_reads_visible_anchors(self):
        session = ArchiveSession(self.index, [], len)
        self.assertIn("Unsupported", session.execute("archive_read", '{"source_id":"msg1"}'))
        hit = session.execute("archive_search", '{"query":"west pilot","channel":"release",'
                              '"author":"Mara","until":"2026-12-01","exact":true}')
        self.assertIn("msg1", hit)
        self.assertNotIn("msg2", hit)
        around = session.execute("archive_read", '{"source_id":"msg1"}')
        self.assertIn("Approved a Monday opening", around)
        self.assertNotIn("msg3", around)

    def test_native_session_feeds_back_tool_messages_and_resolves_actual_source_quotes(self):
        reasons = "provider turn metadata"
        def turn(history, specs, can_read, step):
            self.assertTrue(specs)
            self.assertTrue(can_read)
            if step == 0:
                return {"role": "assistant", "content": None, "reasoning_content": reasons,
                        "tool_calls": [{"id": "call_1", "type": "function", "function": {
                            "name": "archive_search", "arguments": '{"query":"Monday opening","exact":true}'}}]}
            self.assertEqual(history[-2]["reasoning_content"], reasons)
            self.assertEqual(history[-1]["tool_call_id"], "call_1")
            self.assertIn("Approved a Monday opening", history[-1]["content"])
            return {"role": "assistant", "content": json.dumps({"answer": "Monday", "source_ids": ["msg2", "fake"]})}

        result = research(self.index, "When is the west pilot?", "Mara", [], turn, len)
        self.assertEqual(result["answer"], "Monday")
        self.assertEqual(result["source_ids"], ["msg2"])
        self.assertEqual(result["quotes"], [self.index.by_node["msg2"].render()])
        self.assertEqual(result["tool_calls"], 1)

    def test_tool_free_control_gets_no_archive_tools(self):
        def turn(history, specs, can_read, step):
            self.assertFalse(specs)
            self.assertFalse(can_read)
            return {"role": "assistant", "content": '{"answer":"Unknown","source_ids":[]}'}

        result = research(self.index, "When?", "Mara", [], turn, len, allow_tools=False)
        self.assertEqual(result["tool_calls"], 0)
        self.assertFalse(result["quotes"])
