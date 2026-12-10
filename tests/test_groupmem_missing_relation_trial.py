import json
import unittest

from examples.groupmem_missing_relation_trial import plan


class TestMissingRelationPlan(unittest.TestCase):
    def test_requires_verbatim_witness_from_the_advertised_source(self):
        displayed = {
            'S1': {'node': 'Msg_1', 'body': 'Pharmacy IT provides final approval after validation.'},
            'S2': {'node': 'Msg_2', 'body': 'Deployment is scheduled for Friday.'},
        }
        reply = {'source': 'S1', 'quote': 'Pharmacy IT provides final approval',
                 'lookup': 'deadline for Pharmacy IT approval', 'distractor': 'deployment deadline'}
        self.assertEqual(plan(json.dumps(reply), displayed), {
            'anchor': 'Msg_1', 'quote': reply['quote'], 'lookup': reply['lookup'],
            'distractor': reply['distractor'],
        })
        for override in ({'source': 'S2'}, {'source': 'S3'}, {'quote': 'Approval has already been given'},
                         {'lookup': 'deadline\nPharmacy\nIT'}, {'lookup': 'deadline'}, {'distractor': []}):
            with self.subTest(override=override):
                self.assertIsNone(plan(json.dumps({**reply, **override}), displayed))

    def test_no_grounded_search_is_optional(self):
        self.assertIsNone(plan('{}', {}))
