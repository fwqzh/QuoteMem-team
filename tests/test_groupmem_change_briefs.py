import unittest

from examples.groupmem_change_briefs import ChangeBriefIndex
from examples.groupmem_episode_index import EpisodeIndex


class ChangeBriefTest(unittest.TestCase):
    def test_return_original_proposal_and_respect_the_named_phase(self):
        def row(node, phase, text):
            return {"msg_node":node, "timestamp":"2026-01-01T08:00:00", "phase_name":phase,
                    "author":"Sam", "role":"QA", "content":text}

        proposal = "Given the load test failed, I suggest we should revise the rollback timeout."
        archive = EpisodeIndex({"dev":[row("Msg_1","Pilot Validation",proposal),
                                       row("Msg_2","Pilot Validation","We discussed the rollback timeout."),
                                       row("Msg_3","Release Validation",proposal)]}, declared=True)
        index = ChangeBriefIndex(archive)
        question = "What is the current rollout policy for the rollback timeout in Pilot Validation?"
        self.assertEqual(index.retrieve(question, [], ["Msg_3", "Msg_1"]), ["Msg_1"])
        self.assertIn(proposal, index.render(["Msg_1"])[0])
        self.assertNotIn("Msg_2", index.entries)
        self.assertEqual(index.retrieve("Who wrote the load test?", [], ["Msg_1"]), [])

    def test_short_read_escalates_for_missing_evidence(self):
        from examples.groupmem_change_briefs import asks_for_changed_plan, needs_full_context

        self.assertTrue(asks_for_changed_plan("How are we currently handling failed uploads?"))
        self.assertFalse(asks_for_changed_plan("On what date was the final workflow decision made?"))
        self.assertTrue(needs_full_context("The retrieved passages do not specify the rollback plan."))
        self.assertFalse(needs_full_context("Retry twice. The messages do not specify a third attempt."))
