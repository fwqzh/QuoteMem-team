import unittest

from examples.groupmem_episode_index import EpisodeIndex
from examples.groupmem_event_index import cues, decision_keys


def row(node, day, content, *, parent=None, phase="Prepare deployment"):
    return {"msg_node": node, "timestamp": f"2026-12-{day:02d}T10:00:00", "content": content,
            "author": "Sam", "role": "engineer", "phase_name": phase, "topic": "Gateway", "reply_to": parent}


class EventIndexTest(unittest.TestCase):
    def test_a_conditional_change_is_kept_as_tentative(self):
        self.assertEqual(cues("We switched to blue-green deployment."), ("reported change",))
        self.assertEqual(cues("We switched to blue-green deployment if the fallback survives testing."),
                         ("tentative discussion",))
        self.assertEqual(cues("We need a decision before deploying."), ())

    def test_reply_context_has_independent_exact_source_ranges(self):
        archive = EpisodeIndex({
            "Platform": [
                row("old", 1, "The previous fallback used timeouts."),
                row("valid", 2, "Confirmed: keep quorum timeouts.", parent="old", phase="Verify deployment"),
                row("invalid", 2, "Confirmed: use regional retries.", parent="foreign"),
            ],
            "Support": [row("foreign", 1, "Account switchover is finished.")],
        }, declared=True)
        found = {item.span.message.node: item for item in decision_keys(archive)}
        self.assertEqual(found["valid"].span.quote, "Confirmed: keep quorum timeouts.")
        self.assertEqual(found["valid"].parent.message.node, "old")
        self.assertIn("The previous fallback used timeouts", found["valid"].contextual_key(archive))
        self.assertNotIn("The previous fallback used timeouts", found["valid"].quote_key())
        self.assertIsNone(found["invalid"].parent)

    def test_independent_events_keep_their_exact_substrings(self):
        text = "We decided to run the post-cutover checksum check. We switched to a signed fallback archive."
        archive = EpisodeIndex({"Platform": [row("one", 1, text)]}, declared=True)
        items = list(decision_keys(archive))
        self.assertEqual([item.cues for item in items], [("stated decision",), ("reported change",)])
        self.assertEqual([item.span.quote for item in items], [
            "We decided to run the post-cutover checksum check.",
            "We switched to a signed fallback archive.",
        ])
        self.assertLess(items[0].span.end, items[1].span.start)
