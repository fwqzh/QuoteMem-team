from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from examples.groupmem_episode_index import EpisodeIndex
from examples.groupmem_lineage import ROOM, WORKSPACE, extracts, ingest, select
from quotemem_team.store import Store


OLD = "The original freeze on deterministic ordering and duplicate rescheduling is no longer safe."
NEW = "**New plan:** Keep timezone normalization fixed and add a post-retry ordering assertion."


def message(node, text, phase="Calendar Reliability"):
    return {"msg_node": node, "timestamp": "2026-12-03T10:00:00", "content": text,
            "author": "Ravi", "role": "QA engineer", "phase_name": phase, "topic": "Booking"}


class GroupmemLineageTest(unittest.TestCase):
    def test_extracts_exact_paragraphs_and_marks_a_proposal(self):
        source = f"I think we need to change the contract.\n\n{OLD}  \n{NEW}"
        archive = EpisodeIndex({"Calendar": [message("A", source)]}, declared=True)
        report, = extracts(archive)
        self.assertEqual(report.before.quote.strip(), OLD)
        self.assertEqual(report.after.quote, NEW)
        self.assertEqual(source[report.after.start:report.after.end], NEW)
        self.assertTrue(report.proposed)

    def test_skips_an_unpaired_or_ambiguous_report(self):
        transcripts = {"Calendar": [
            message("A", OLD),
            message("B", NEW),
            message("C", f"{OLD}\n\n{NEW}\n\nNew rule: Also retain the fallback endpoint."),
        ]}
        self.assertEqual(list(extracts(EpisodeIndex(transcripts, declared=True))), [])

    def test_old_wording_finds_the_report_through_room_history(self):
        transcripts = {"Calendar": [
            message("A", f"{OLD}\n\n{NEW}"),
            message("B", "Another unrelated maintenance comment.", "Provider Rollout"),
        ]}
        with TemporaryDirectory() as directory:
            store = Store(Path(directory))
            self.addCleanup(store.close)
            tokens, records, scopes = ingest(store, transcripts, ["Sam"])
            key, = records
            reader = tokens["Sam"]
            with store.transaction() as db:
                actor = store.authenticate(db, WORKSPACE, "Bearer " + reader)
                item, = store.state_view(db, actor, {"room_id": ROOM, "key": key})["states"]
                new, old = item["history"]
                self.assertEqual(old["valid_to_seq"], new["valid_from_seq"])
                self.assertEqual(old["author"], new["author"])
                current, = store.state_view(db, actor, {"room_id": ROOM, "key": key,
                                                       "at_seq": old["valid_from_seq"]})["states"]
                self.assertEqual(current["current"]["evidence"]["quote"], OLD)
            question = "In Calendar Reliability, what replaced the deterministic ordering freeze?"
            packet, = select(store, reader, question, records, scopes)
            self.assertEqual(packet["matched_version"], "earlier_revision")
            self.assertLess(packet["passage"].index(NEW), packet["passage"].index(OLD))
            self.assertEqual(select(store, reader, question.replace("Calendar Reliability", "Provider Rollout"),
                                    records, scopes), [])
