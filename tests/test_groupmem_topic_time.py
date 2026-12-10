import unittest

from examples.groupmem_episode_index import EpisodeIndex
from examples.groupmem_topic_clauses import TopicClauses
from examples.groupmem_topic_time import TopicTime


def source(number, day, time, topic="Release"):
    return {
        "msg_node": f"Msg_{number}", "timestamp": f"2025-07-{day:02}T{time}:00:00",
        "content": "freeze selectors during the rollout", "author": "A", "role": "Maintainer",
        "topic": topic, "phase_name": "Release checks", "reply_to": None,
    }


class TestTopicTime(unittest.TestCase):
    def test_time_and_scope_boundaries_with_outstanding_exclusion(self):
        index = TopicTime(EpisodeIndex({
            "Build": [
                source(1, 1, "12"), source(2, 1, "16"), source(3, 2, "04"),
                source(4, 2, "05"), source(5, 1, "16", "Audit"),
            ],
            "Security": [source(6, 1, "16")],
        }, declared=True))
        windows, control, local = index.pools(("Msg_2", "Msg_1", "Msg_1"), exclude={"Msg_1"})
        self.assertEqual(len(windows), 1)
        self.assertEqual(windows[0].anchors, ("Msg_1", "Msg_2"))
        self.assertEqual(control, {"Msg_2", "Msg_3", "Msg_4"})
        self.assertEqual(local, {"Msg_2", "Msg_3"})

    def test_diffuse_and_isolated_hits_do_not_open_a_window(self):
        index = TopicTime(EpisodeIndex({"Build": [
            source(1, 1, "00"), source(2, 1, "09"), source(3, 3, "12"),
        ]}, declared=True))
        self.assertEqual(index.pools(("Msg_1", "Msg_2", "Msg_3")), ((), set(), set()))

    def test_overlapping_time_windows_return_each_source_once(self):
        index = TopicTime(EpisodeIndex({"Build": [
            source(1, 1, "03"), source(2, 1, "04"), source(3, 1, "11"),
            source(4, 1, "20"), source(5, 1, "21"),
        ]}, declared=True))
        windows, _, local = index.pools(("Msg_1", "Msg_2", "Msg_4", "Msg_5"))
        self.assertEqual(len(windows), 2)
        self.assertEqual(local, {f"Msg_{n}" for n in range(1, 6)})

    def test_clause_search_preserves_the_exact_relevant_sentence(self):
        left = source(1, 1, "03")
        left["content"] = "The reporting format stays fixed. We changed the canary rollback deadline to Friday."
        right = source(2, 1, "04")
        right["content"] = "The canary looks good. The rollback remains open. The deadline needs discussion."
        index = TopicClauses(TopicTime(EpisodeIndex({"Build": [left, right]}, declared=True)))
        selected, = index.rank("What is the current canary rollback deadline?", {"Msg_1", "Msg_2"}, limit=1)
        self.assertEqual(selected.message.node, "Msg_1")
        self.assertEqual(selected.quote, "We changed the canary rollback deadline to Friday.")
