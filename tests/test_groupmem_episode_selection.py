import unittest

from examples.groupmem_episode_selection import phase_reader_context, select_archived_quotes


class EpisodeSourceSelectionTest(unittest.TestCase):
    def test_only_available_sources_are_passed_to_the_answer_reader(self):
        sources = {"s1": "Confirmed for Monday.", "s2": "Earlier proposal was Thursday."}
        result = select_archived_quotes("When?", "Liu", "archive", sources,
                                        lambda system, user: '{"ids":["s1","invented","s1"]}')
        self.assertEqual(result, [sources["s1"]])
        passages = phase_reader_context(["prior"], result, lambda value: len("\n\n".join(value)), budget=12)
        self.assertEqual(passages, ["prior"])

    def test_focused_reader_keeps_original_when_no_verified_source_fits(self):
        size = lambda parts: sum(map(len, parts))
        self.assertEqual(phase_reader_context(["prior"], ["source"], size, focused=True), ["source"])
        self.assertEqual(phase_reader_context(["prior"], ["source"], size, budget=4, focused=True), ["prior"])
