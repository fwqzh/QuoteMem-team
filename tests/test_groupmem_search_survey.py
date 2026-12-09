import unittest

from examples.groupmem_evidence_inquiry import ArchiveCatalog
from examples.groupmem_search_survey import survey


def message(number, text, phase):
    return {
        "msg_node": f"Msg_{number}", "timestamp": f"2026-01-{number:02d}T12:00:00+00:00",
        "author": "alex", "role": "reviewer", "content": text, "phase_name": phase,
    }


class SearchSurveyTests(unittest.TestCase):
    def setUp(self):
        self.catalog = ArchiveCatalog({
            "engineering": [message(1, "Falcon approval threshold copper.", "Early"),
                            message(2, "Falcon threshold approval pending.", "Early"),
                            message(3, "Falcon threshold deferred.", "Late")],
            "operations": [message(4, "Falcon threshold changed.", "Late"),
                           message(5, "Orchid escalation signed.", "Late")],
        })

    def test_vocab_and_counts_stay_in_scope(self):
        lanes = {(item.phase, item.channel): item for item in survey(self.catalog, "Falcon threshold")}
        self.assertEqual({key: value.hits for key, value in lanes.items()},
                         {("Early", "engineering"): 2, ("Late", "engineering"): 1, ("Late", "operations"): 1})
        self.assertEqual(set(lanes["Early", "engineering"].coverage), {"falcon", "threshold"})
        self.assertEqual(lanes["Early", "engineering"].vocabulary, ("approval",))
        self.assertEqual(lanes["Late", "operations"].vocabulary, ())

    def test_limits_and_deterministic_order(self):
        self.assertEqual(survey(self.catalog, "apple"), ())
        self.assertEqual(survey(self.catalog, "Falcon", rows=0), ())
        self.assertEqual(survey(self.catalog, "Falcon", rows=1), survey(self.catalog, "Falcon")[:1])
