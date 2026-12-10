import unittest

from examples.groupmem_episode_index import EpisodeIndex
from examples.groupmem_phase_branch_trial import PhaseBranches


def message(number, body, *, phase='API Contract Baseline', parent=None):
    return {
        'msg_node': f'Msg_{number}', 'timestamp': f'2026-01-01T0{number}:00:00',
        'content': body, 'phase_name': phase, 'topic': 'Platform integration',
        'author': 'Ada' if number % 2 else 'Bo', 'role': 'engineer', 'reply_to': parent,
    }


class TestPhaseBranches(unittest.TestCase):
    def test_duplicate_phase_title_and_invalid_reply_do_not_join_scope(self):
        archive = EpisodeIndex({
            'Platform': [
                message(1, 'Freeze pagination limit at 20.'),
                message(2, 'The pagination limit remains in discussion.', parent='Msg_1'),
                message(3, 'The original pagination limit is unsafe.\n\nNew plan: raise the pagination limit to 50.',
                        phase='API Contract Baseline - Revision 2', parent='Msg_2'),
                message(4, 'Another limit remains pending.', parent='Msg_5'),
            ],
            'Other': [message(5, 'Different pagination policy.', parent='Msg_1')],
        }, declared=True)
        ranker = PhaseBranches(archive)
        self.assertEqual(ranker.parents, {'Msg_2': 'Msg_1', 'Msg_3': 'Msg_2'})
        self.assertEqual(ranker.lineage['Msg_3'], ('Msg_3', 'Msg_2', 'Msg_1'))
        self.assertEqual(ranker.replacements, {'Msg_3'})

        question = 'What is the current API Contract Baseline pagination limit?'
        anchors = ['Msg_1', 'Msg_2']
        scores = dict.fromkeys(archive.membership, 0.1)
        scopes, plain, linked = ranker.queues(question, anchors, set(anchors), scores)
        self.assertIn(archive.membership['Msg_3'], scopes)
        self.assertIn('Msg_3', linked)
        self.assertEqual(set(plain), set(linked))
        self.assertTrue({'Msg_1', 'Msg_2', 'Msg_5'}.isdisjoint(linked))

        old = 'Under the earlier API Contract Baseline rule, what was the pagination limit?'
        self.assertNotIn(archive.membership['Msg_3'], ranker.scopes(old, anchors))
