import unittest

from examples.groupmem_updates import UpdateIndex, pack


def message(node, timestamp, content, *, reply_to=None, **metadata):
    return {"msg_node": node, "timestamp": timestamp, "author": "Sara", "role": "lead",
            "content": content, "reply_to": reply_to, **metadata}


class GroupMemUpdateTest(unittest.TestCase):
    def test_follows_reply_and_returns_only_source_text(self):
        old = message("old", "2026-10-02T10:00:00", "Launch approval limits the Pilot to the US region.")
        update = message("update", "2026-10-02T12:00:00", "Launch approval now switches the Pilot to EU only.",
                         reply_to="old")
        distractor = message("other", "2026-10-03T10:00:00", "Shipping will switch to a new vendor.",
                             decision_change_metadata={"answer": "Launch approval authorizes Pilot tracking."})
        transcripts = {"launch": [old, update], "logistics": [distractor]}
        index = UpdateIndex(transcripts)
        query = "What is the current Launch approval for the Pilot?"
        initial = ["launch / old / old\n" + old["content"]]
        [found] = index.retrieve(query, initial)
        self.assertEqual(found.node, "update")
        self.assertTrue(found.render().endswith(update["content"]))
        self.assertEqual(index.retrieve("Who organized shipping?", initial), [])

    def test_budget_keeps_top_passages_and_never_splits_quotes(self):
        original = ["alpha", "beta", "gamma", "å" * 10, "tail"]
        evidence = "确认路径"
        result = pack(original, [evidence])
        self.assertEqual(result[:3], original[:3])
        self.assertEqual(result[3], evidence)
        self.assertLessEqual(len("\n\n".join(result).encode()), len("\n\n".join(original).encode()))
        self.assertEqual(pack(original, ["远" * 40]), original)
