import unittest

from examples.groupmem_evidence_paths import EvidencePaths, artifact_links, assemble, order_sources, select
from examples.groupmem_updates import TranscriptIndex


def message(node, day, text, parent=None, author="Alex"):
    return {"msg_node": node, "timestamp": f"2026-12-{day:02d}T10:00:00", "author": author,
            "role": "release engineer", "reply_to": parent, "content": text}


class EvidencePathsReplayTest(unittest.TestCase):
    def setUp(self):
        self.index = TranscriptIndex({
            "deployments": [message("a", 1, "The Juniper deployment is on Monday. See https://doc.test/launch."),
                            message("b", 2, "Confirmed: switch to Wednesday instead.", "a"),
                            message("c", 2, "The Juniper deployment is unrelated to this maintenance plan.", "future"),
                            message("future", 3, "The retrospective has a new unrelated schedule.")],
            "planning": [message("d", 3, "The capacity plan for https://doc.test/launch? needs backup.", "a")],
        })
        self.paths = EvidencePaths(self.index)

    def test_scope_time_and_links(self):
        self.assertEqual(self.paths.parent["b"].node, "a")
        self.assertNotIn("c", self.paths.parent)
        self.assertNotIn("d", self.paths.parent)
        link = ("doc.test", "/launch", "")
        self.assertEqual(artifact_links("Use https://DOC.test/launch. Again (https://doc.test/launch)"), (link,))
        self.assertIn("d", {node for node, _ in self.paths.linked(self.index.by_node["a"], {})})

    def test_sources_remain_verbatim_and_update_order_is_explicit(self):
        question = "When is the current Juniper deployment?"
        bank = self.paths.candidates(question, "Alex", [])
        self.assertIn("b", {entry.message.node for entry in bank})
        chosen = [self.index.by_node[node] for node in ("d", "b", "a")]
        relation = order_sources(self.paths, chosen)
        self.assertEqual(relation, [("a", None), ("b", "Reply with change cue to a"), ("d", "Shared reference with a")])
        ranked = select(bank, lambda values: list(range(len(values))))
        fit = assemble([], ranked, lambda passages: sum(map(len, passages)), 1000)
        self.assertTrue(all(passage in {item.render() for item in self.index.by_node.values()} for passage in fit))
