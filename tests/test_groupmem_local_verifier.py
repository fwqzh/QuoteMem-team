import unittest

from examples.groupmem_local_verifier import candidates, selection, validate


class LocalVerifierTests(unittest.TestCase):
    def test_only_a_source_in_the_packet_can_support_a_switch(self):
        packet = {"options": [["Billing owns the freeze.", [0]], ["Marcus owns the freeze.", [1]]],
                  "sources": [{"quote": "Marcus owns the freeze.", "head": "Original"}]}
        reply = '{"choice":"A","status":"supported","sources":["S1"]}'
        self.assertEqual(selection(reply, packet, [1, 0]), 1)
        self.assertEqual(selection(reply, packet, [0, 1]), 0)
        self.assertEqual(validate(reply.replace("S1", "S2"), packet, [1, 0]), 0)

    def test_unknown_cannot_switch_without_an_open_issue(self):
        packet = {"options": [["Billing owns the freeze.", [0]], ["I cannot confirm the owner.", [1]]],
                  "sources": [{"quote": "Billing owns the freeze.", "head": "Original"}]}
        reply = '{"choice":"B","status":"open","sources":["S1"]}'
        self.assertIsNone(selection(reply, packet, [0, 1]))
        packet["sources"][0]["quote"] = "The owner for this freeze is still open."
        self.assertEqual(selection(reply, packet, [0, 1]), 1)

    def test_deduplication_does_not_use_the_saved_verdicts(self):
        base = {"answer": "Billing.", "correct": True}
        event = {"arms": {"ordinary": {"answer": "billing", "correct": False},
                          "linked_event": {"answer": "Operations.", "correct": True}}}
        _, options = candidates(base, event, [])
        self.assertEqual(options, [("Billing.", [0, 1]), ("Operations.", [2])])


if __name__ == "__main__":
    unittest.main()
