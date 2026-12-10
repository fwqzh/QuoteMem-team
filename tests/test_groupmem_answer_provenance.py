from types import SimpleNamespace
import unittest

from examples.groupmem_answer_provenance import MODEL, Run, answer_prompt, resolve
from quotemem_team.store import digest


class AnswerProvenanceTests(unittest.TestCase):
    def test_the_reader_formats_differ_only_after_the_asker(self):
        question = SimpleNamespace(asker="User_2", query="Asked by User_2: Who owns the report?")
        original = answer_prompt(question, ["Message"], paired=False)
        paired = answer_prompt(question, ["Message"], paired=True)
        self.assertNotEqual(original, paired)
        self.assertEqual(original.replace("User_2\n\nQuestion:", "User_2\nQuestion:", 1), paired)

    def test_reused_answer_is_resolved_with_its_original_stage(self):
        question, system, prompt = "finance/case", "reader", "question"
        stage = "answer_linked_event"
        key = digest([question, stage, system, prompt, True, 8192])
        run = Run({}, {key: {"case": question, "stage": stage, "reply": "User_2", "end": "stop"}}, {}, True)
        fingerprint = resolve(run, question, ("ordinary", "linked_event"), "agent",
                              system, prompt, {"answer": "User_2"}, lambda value: value)
        self.assertEqual(fingerprint, digest([MODEL, system, prompt, True, 8192]))
        with self.assertRaises(ValueError):
            resolve(run, question, ("ordinary", "linked_event"), "agent",
                    system, prompt, {"answer": "User_3"}, lambda value: value)


if __name__ == "__main__":
    unittest.main()
