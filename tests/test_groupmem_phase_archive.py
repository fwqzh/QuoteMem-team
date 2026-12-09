import unittest

from examples.groupmem_phase_archive import select_phases


class PhaseArchiveTests(unittest.TestCase):
    def test_reads_whole_phases_within_the_remaining_budget(self):
        sizes = {"too-large": 101, "wanted": 74, "skipped": 30, "other": 24}
        scopes = ["too-large", "wanted", "wanted", "skipped", "other"]
        self.assertEqual(select_phases(scopes, sizes, budget=100, limit=3), ["wanted", "other"])
        self.assertEqual(select_phases(scopes, sizes, budget=100, limit=1), ["wanted"])
