import unittest

from examples.groupmem_missing_update_probe import evaluate


class MissingUpdateProbeTests(unittest.TestCase):
    def test_blind_prompt_excludes_reference_and_additions_keep_the_prefix(self):
        prefix = ["ordinary evidence"]
        packet = {
            "context": prefix, "retained": {"R1": {"node": "Msg_1", "text": "ordinary evidence"}},
            "banks": {
                "dense": {"E1": {"node": "Msg_2", "text": "dense source"}},
                "outside": {"E1": {"node": "Msg_3", "text": "outside source"}},
            },
            "prior_status": "partial",
        }
        item = {"asking_user_id": "A", "question": "What changed?", "answer": "unique reference value"}
        prompts_seen = {}

        def call(case, stage, system, prompt, thinking, limit):
            prompts_seen[stage] = prompt
            return '{"status":"complete","sources":["R1","E1"]}', "stop"

        def standard(case, prompts, parser, item, baseline, inputs, call):
            self.assertEqual(inputs["ordinary"]["context"], prefix)
            self.assertEqual(inputs["question_bank"]["context"], [*prefix, "dense source"])
            self.assertEqual(inputs["reference_bank"]["context"], [*prefix, "dense source"])
            self.assertEqual(inputs["reference_outside"]["context"], [*prefix, "outside source"])
            return {}

        result = evaluate(standard, lambda passages: len(" ".join(passages)), "case",
                          {}, {}, item, {}, packet, call)
        self.assertNotIn(item["answer"], prompts_seen["select_question_bank"])
        self.assertNotIn("outside source", prompts_seen["select_question_bank"])
        self.assertIn(item["answer"], prompts_seen["select_reference_outside"])
        self.assertEqual(result["selection"]["question_bank"]["appended"], ["Msg_2"])
        self.assertEqual(prefix, ["ordinary evidence"])


class IndependentBankTests(unittest.TestCase):
    def test_partial_evidence_appends_to_intact_context(self):
        from examples.groupmem_independent_bank_trial import evaluate as independent

        case = {"question": "What changed?", "asking_user_id": "A", "answer": "unique answer"}
        original = ["already displayed"]
        packet = {"context": original, "bank": {"E1": {"node": "new", "text": "new original"}}}

        def call(identifier, stage, system, user, thinking, limit):
            self.assertNotIn(case["answer"], user)
            self.assertNotIn(original[0], user)
            self.assertIn("new original", user)
            return '{"status":"partial","sources":["E1"]}', "stop"

        def standard(identifier, prompts, parser, item, baseline, inputs, call):
            self.assertEqual(inputs["ordinary"]["context"], original)
            self.assertEqual(inputs["independent_partial"]["context"], [*original, "new original"])
            return {}

        result = independent(standard, lambda values: len(" ".join(values)), "case",
                             {}, {}, case, {}, packet, call)
        self.assertEqual(result["selection"], {"status": "partial", "appended": ["new"]})
        self.assertEqual(original, ["already displayed"])
