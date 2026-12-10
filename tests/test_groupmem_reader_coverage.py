from types import SimpleNamespace
import unittest
from unittest.mock import patch

from examples.groupmem_reader_coverage_trial import covered_packet
from quotemem_team.search import terms


class ReaderCoverageTests(unittest.TestCase):
    def test_undercovered_facet_can_win_a_slot_without_changing_existing_evidence(self):
        archive = self.archive(repeated="deployment", separate="rollback")
        prefix = ["deployment deployment deployment"]
        with patch("examples.groupmem_reader_coverage_trial.READ_SOURCES", 1):
            context, sources, added = covered_packet(
                prefix, "deployment, rollback", ["repeated", "separate"], archive, self.measure)
        self.assertEqual(context, [*prefix, "rollback"])
        self.assertEqual(sources, [{"node": "separate", "range": None}])
        self.assertEqual(added, 1)

    def test_message_that_does_not_fit_does_not_consume_coverage(self):
        archive = self.archive(long="rollback " * 18, repeated="deployment", separate="rollback")
        prefix = ["deployment deployment deployment"]
        with patch("examples.groupmem_reader_coverage_trial.READ_TOKENS", 1):
            context, sources, added = covered_packet(
                prefix, "deployment, rollback", ["long", "repeated", "separate"], archive, self.measure)
        self.assertEqual(context, [*prefix, "rollback"])
        self.assertEqual(sources, [{"node": "separate", "range": None}])
        self.assertEqual(added, 1)

    @staticmethod
    def measure(passages):
        return sum(len(passage.split()) for passage in passages)

    @staticmethod
    def archive(**messages):
        index = SimpleNamespace(
            by_node={node: SimpleNamespace(text=text, words=terms(text), render=lambda text=text: text)
                     for node, text in messages.items()},
            term_weights={"deployment": 3.0, "rollback": 3.0},
        )
        return SimpleNamespace(transcript=index, membership={node: 0 for node in messages},
                               episodes=[SimpleNamespace(phase=None)])
