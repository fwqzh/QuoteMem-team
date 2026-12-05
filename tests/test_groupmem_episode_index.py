import unittest

from examples.groupmem_episode_index import EpisodeIndex


def entry(node, day, phase, text, **fields):
    return {"msg_node": node, "timestamp": f"2026-12-{day:02d}T10:00:00", "content": text,
            "author": "Ravi", "role": "engineer", "phase_name": phase, "topic": "", **fields}


class EpisodeIndexTest(unittest.TestCase):
    def test_declared_phase_excludes_a_lexical_match_in_a_neighboring_phase(self):
        transcript = {"release": [entry("a", 1, "Security & Compliance", "Rollout got approval on Wednesday."),
                                  entry("b", 2, "Release Coordination", "The Security and Compliance rollout got approval on Thursday.")]}
        declared = EpisodeIndex(transcript, declared=True)
        results, named = declared.retrieve("When was rollout approved in Security and Compliance?", "Ravi", [])
        self.assertTrue(named)
        self.assertEqual([r.node for r in results], ["a"])
        self.assertIn("Phase: Security & Compliance", declared.render(results[0]))

    def test_plain_index_ignores_supplied_phase_labels_and_generation_fields(self):
        first = {"release": [entry("a", 1, "Security & Compliance", "Rollout got approval on Wednesday.",
                                   is_noise=True, answer="invented") ]}
        second = {"release": [{**first["release"][0], "phase_name": "Different", "is_noise": False, "answer": "different"}]}
        before, after = EpisodeIndex(first), EpisodeIndex(second)
        left, named = before.retrieve("When was rollout approved?", "Ravi", [])
        right, _ = after.retrieve("When was rollout approved?", "Ravi", [])
        self.assertFalse(named)
        self.assertEqual([before.render(r) for r in left], [after.render(r) for r in right])
        self.assertIn("Rollout got approval on Wednesday", before.render(left[0]))
        self.assertNotIn("invented", before.render(left[0]))
