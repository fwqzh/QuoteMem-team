import json
import unittest

from examples.groupmem_episode_index import EpisodeIndex
from examples.groupmem_state_writer import DecisionStates, numbered_excerpts


def source(node, day, text, parent=None, phase="Atlas rollout"):
    return {"msg_node": node, "timestamp": f"2026-12-{day:02d}T10:00:00", "content": text,
            "author": "Ravi", "role": "engineer", "phase_name": phase, "reply_to": parent}


def observation(node, quote, value, kind="establish", previous=""):
    return {"id": node, "subject": "rollout window", "value": value, "quote": quote,
            "kind": kind, "previous": previous}


class DecisionStatesTest(unittest.TestCase):
    def setUp(self):
        self.m1 = "We agreed the rollout window is Friday."
        self.m2 = "Maybe replace the rollout window with Monday."
        self.m3 = "We agreed to switch to Tuesday instead."
        self.m4 = "We agreed the rollout window is Wednesday instead of Tuesday."
        self.m5 = "We agreed the rollout window is Monday."
        self.archive = EpisodeIndex({"release": [
            source("Msg_1",1,self.m1), source("Msg_2",2,self.m2,"Msg_1"),
            source("Msg_3",3,self.m3,"Msg_1"), source("Msg_4",4,self.m4,"Msg_3",phase="Beta rollout"),
            source("Msg_5",5,self.m5),
        ]}, declared=True)

    def test_only_source_grounded_replacement_advances_the_head(self):
        states = DecisionStates(self.archive)
        supplied = [observation("Msg_3",self.m3,"Tuesday","replace","Msg_1"),
                    observation("Msg_1",self.m1,"Friday"), observation("Msg_2",self.m2,"Monday","proposal"),
                    observation("Msg_4",self.m4,"Wednesday","replace","Msg_3"),
                    observation("Msg_5",self.m5,"Monday")]
        actions, invalid = states.ingest(json.dumps({"observations":supplied}), self.archive.transcript.by_node)
        self.assertEqual(invalid, 0)
        self.assertEqual([verdict for _,verdict in actions], ["committed","proposal","committed","prior","conflict"])
        self.assertEqual([item.value for item in states.heads.values()], ["Tuesday"])

    def test_unoffered_ids_and_invented_quotes_create_no_state(self):
        states = DecisionStates(self.archive)
        supplied = [observation("Msg_1",self.m1,"Friday"), observation("Msg_5",self.m1,"Friday")]
        actions, invalid = states.ingest(json.dumps({"observations":supplied}), {"Msg_5"})
        self.assertEqual((actions,invalid), ([],2))
        self.assertEqual(states.heads, {})

    def test_a_conditional_replacement_never_changes_the_active_state(self):
        conditional = "If the sponsor responds, replace the rollout window with Monday instead."
        archive = EpisodeIndex({"release": [source("Msg_1", 1, self.m1),
                                           source("Msg_2", 2, conditional, "Msg_1")]}, declared=True)
        states = DecisionStates(archive)
        drafts = [observation("Msg_1", self.m1, "Friday"),
                  observation("Msg_2", conditional, "Monday", "replace", "Msg_1")]
        actions, invalid = states.ingest(json.dumps({"observations": drafts}), {"Msg_1", "Msg_2"})
        self.assertEqual([verdict for _, verdict in actions], ["committed", "uncommitted"])
        self.assertEqual(invalid, 0)
        self.assertEqual([item.value for item in states.heads.values()], ["Friday"])

    def test_numbered_evidence_reconstructs_original_values_and_keeps_history(self):
        states = DecisionStates(self.archive)
        messages = [self.archive.transcript.by_node[node] for node in ("Msg_1", "Msg_3")]
        _, inventory = numbered_excerpts(messages)
        drafts = [
            {"source":"Msg_1#1", "subject":"rollout window", "value":"fabricated value", "kind":"establish"},
            {"source":"Msg_3#1", "subject":"rollout window", "value":"Tuesday", "kind":"replace",
             "previous":"Msg_1#1"},
            {"source":"Msg_3#2", "subject":"rollout window", "value":"Monday", "kind":"replace",
             "previous":"Msg_1#1"},
        ]
        changes, invalid = states.ingest_numbered(json.dumps({"observations": drafts}), inventory)
        self.assertEqual(invalid, 1)
        self.assertEqual([verdict for _,verdict in changes], ["committed", "committed"])
        self.assertEqual([row.value for rows in states.histories.values() for row in rows], [self.m1, "Tuesday"])

    def test_next_batch_can_reference_a_head_only_in_its_own_scope(self):
        states = DecisionStates(self.archive)
        read = self.archive.transcript.by_node
        _, initial, _ = states.writer_context([read["Msg_1"]])
        first = {"source": "Msg_1#1", "subject": "rollout window", "value": "Friday", "kind": "establish"}
        states.ingest_numbered(json.dumps({"observations": [first]}), initial)
        _, _, foreign = states.writer_context([read["Msg_4"]])
        self.assertEqual(foreign, {})
        text, incoming, old = states.writer_context([read["Msg_3"]])
        self.assertEqual(old["State1"].message.node, "Msg_1")
        self.assertIn("State1 | rollout window | Friday", text)
        new = {"source": "Msg_3#1", "subject": "rollout window", "value": "Tuesday", "kind": "replace",
               "previous": "State1"}
        invalid = {**first, "source": "State1"}
        results, rejected = states.ingest_numbered(json.dumps({"observations": [new, invalid]}), incoming, priors=old)
        self.assertEqual([verdict for _, verdict in results], ["committed"])
        self.assertEqual(rejected, 1)

    def test_future_heads_are_hidden_from_a_historical_batch(self):
        states = DecisionStates(self.archive)
        later = observation("Msg_5", self.m5, "Monday")
        results, _ = states.ingest(json.dumps({"observations": [later]}), {"Msg_5"})
        self.assertEqual(results[0][1], "committed")
        early = self.archive.transcript.by_node["Msg_1"]
        text, _, priors = states.writer_context([early])
        self.assertEqual(priors, {})
        self.assertNotIn("Monday", text)

    def test_a_decision_request_does_not_settle_either_option(self):
        for message in ("Decision: keep the rollout window or shift to Monday.",
                        "Please deliver the rollout window decision by Thursday."):
            source_archive = EpisodeIndex({"release": [source("Msg_1", 1, message)]}, declared=True)
            states = DecisionStates(source_archive)
            row = observation("Msg_1", message, "rollout window")
            results, _ = states.ingest(json.dumps({"observations": [row]}), {"Msg_1"})
            self.assertEqual(results[0][1], "uncommitted")
            self.assertEqual(states.heads, {})

    def test_history_retains_proposals_without_altering_the_active_value(self):
        states = DecisionStates(self.archive)
        rows = [observation("Msg_1", self.m1, "Friday"),
                observation("Msg_2", self.m2, "Monday", "proposal"),
                observation("Msg_3", self.m3, "Tuesday", "replace", "Msg_1")]
        states.ingest(json.dumps({"observations": rows}), self.archive.transcript.by_node)
        proposal_reply = json.dumps({"observations": rows[1:2]})
        states.ingest(proposal_reply, self.archive.transcript.by_node)
        scope = self.archive.membership["Msg_1"]
        timeline = states.history(scope, "rollout window")
        self.assertEqual([(row.value, kind) for row, kind in timeline],
                         [("Friday", "committed"), ("Monday", "proposal"), ("Tuesday", "committed")])
        cutoff = self.archive.transcript.by_node["Msg_2"].time
        self.assertEqual(states.history(scope, "rollout window", as_of=cutoff), timeline[:2])
        self.assertEqual([row.value for row in states.heads.values()], ["Tuesday"])
        self.assertEqual(states.history(self.archive.membership["Msg_4"], "rollout window"), ())
