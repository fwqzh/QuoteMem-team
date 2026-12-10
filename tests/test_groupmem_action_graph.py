import unittest

from examples.groupmem_action_graph import Action, ActionGraph
from examples.groupmem_episode_index import EpisodeIndex


def message(number, text, reply=None):
    return {'msg_node': f'Msg_{number}', 'timestamp': f'2026-01-01T0{number}:00:00',
            'content': text, 'phase_name': 'Contract Validation', 'topic': 'Integration',
            'author': 'Dana', 'role': 'Engineer', 'reply_to': reply}


def action(number, verb, body, obj, *, status='statement'):
    start = body.index(verb)
    return Action(f'Msg_{number}', verb, (0, len(body)), (start, start + len(verb)), (), (),
                  frozenset(), frozenset(obj), status, False)


class TestActionGraph(unittest.TestCase):
    def test_links_require_shared_object_or_artifact_and_a_valid_source_path(self):
        reference = 'https://work.example/contract'
        first = 'Review the original calibration contract ' + reference
        second = 'Review the calibration contract again after QA.'
        third = 'Review the calibration contract in another room.'
        fourth = 'Reopen the supporting decision in ' + reference
        fifth = 'Summarize training budget changes.'
        archive = EpisodeIndex({
            'Ops': [message(1, first), message(2, second, 'Msg_1'), message(5, fifth, 'Msg_1')],
            'Engineering': [message(3, third, 'Msg_1'), message(4, fourth)],
        }, declared=True)
        entries = [
            action(1, 'Review', first, {'calibration', 'contract'}),
            action(2, 'Review', second, {'calibration', 'contract'}),
            action(3, 'Review', third, {'calibration', 'contract'}),
            action(4, 'Reopen', fourth, {'supporting', 'decision'}),
            action(5, 'Summarize', fifth, {'training', 'budget'}),
        ]
        graph = ActionGraph(archive, entries)
        self.assertEqual(graph.neighbors(0), [(1, 'reply'), (3, 'artifact')])
        self.assertEqual(graph.quote(entries[0]), first)

    def test_query_retrieval_keeps_shown_originals_out_of_both_lanes(self):
        first = 'Publish the verification checklist.'
        second = 'Publish the verification checklist once QA confirms it.'
        archive = EpisodeIndex({'Ops': [message(1, first), message(2, second, 'Msg_1')]}, declared=True)
        graph = ActionGraph(archive, [action(1, 'Publish', first, {'verification', 'checklist'}),
                                      action(2, 'Publish', second, {'verification', 'checklist'})])
        direct, linked, _ = graph.candidates('What is the verification checklist?', '', {'publish'}, {'Msg_1'}, ['Msg_2'])
        self.assertEqual(direct, ['Msg_2'])
        self.assertEqual(linked, ['Msg_2'])
