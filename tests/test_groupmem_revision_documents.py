import unittest

from examples.groupmem_episode_index import Episode
from examples.groupmem_revision_documents import replacement_document
from examples.groupmem_revision_documents_trial import complement
from examples.groupmem_updates import TranscriptIndex


def message(text):
    return TranscriptIndex({"Reporting": [{
        "msg_node": "Msg_1", "content": text, "author": "User_1", "role": "Analyst",
        "timestamp": "2025-01-01T00:00:00",
    }]}).by_node["Msg_1"]


class RevisionDocumentTests(unittest.TestCase):
    def test_keeps_source_offsets_for_previous_and_replacement(self):
        old = "The original daily export had no way to replay partial batches."
        new = "**New plan:**\n- Keep the hourly snapshot.\n- Replay failed records only."
        source = message(f"Quick update.\n\n{old}\n\n{new}\n\nCould we review on Friday?")
        entry = replacement_document(source)
        self.assertIs(entry.message, source)
        self.assertEqual(entry.background.quote.strip(), old)
        self.assertEqual(entry.replacement.quote, new)
        before, after, combined = entry.keys(Episode("Reporting", "Exports", "Reliability", (source,)))
        self.assertIn(old, before)
        self.assertIn("Replay failed records only", after)
        self.assertIn(old, combined)
        self.assertNotIn("review on Friday", combined)

    def test_an_initial_plan_does_not_imply_a_revision(self):
        source = message("Kickoff with data owners.\n\nNew plan: export both samples this week.")
        self.assertIsNone(replacement_document(source))

    def test_does_not_connect_separate_messages_or_empty_replacements(self):
        source = message("Earlier attempts lacked replay controls.\n\nUpdated plan:\n\nNext meeting on Friday.")
        self.assertIsNone(replacement_document(source))


    def test_inline_replacement_keeps_old_and_new_text_in_one_source(self):
        source = message(
            "The earlier plan relied on nightly exports. "
            "So let's publish the verified snapshot before the afternoon check."
        )
        self.assertIsNone(replacement_document(source))
        entry = replacement_document(source, discourse=True)
        self.assertIn("earlier plan", entry.background.quote)
        self.assertIn("verified snapshot", entry.replacement.quote)

    def test_current_plan_uses_one_revision_candidate(self):
        rankings = ["A", "B", "C", "D"]
        question = "What is the current plan for replay?"
        self.assertEqual(complement(question, rankings, ["D", "E"]), ["A", "B", "D", "C"])
        self.assertEqual(complement(question, rankings, ["B", "E"]), rankings)
        self.assertEqual(complement("Who posted the report?", rankings, ["E"]), rankings)


if __name__ == "__main__":
    unittest.main()
