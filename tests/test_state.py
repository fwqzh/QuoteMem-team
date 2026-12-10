"""State-view acceptance: logical validity intervals and speaker beliefs."""

import json
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from quotemem_team.__main__ import handler
from quotemem_team.mcp import Bridge, list_tools
from quotemem_team.store import Store, encode


class StateViewTest(unittest.TestCase):
    def setUp(self):
        self.folder = TemporaryDirectory(prefix="state-view-")
        self.addCleanup(self.folder.cleanup)
        self.store = Store(Path(self.folder.name))
        self.addCleanup(self.store.close)
        self.admin = self.store.member("project", "lead", "admin")
        self.alice = self.store.member("project", "alice", "member")
        self.bob = self.store.member("project", "bob", "member")
        server = ThreadingHTTPServer(("127.0.0.1", 0), handler(self.store))
        thread = threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.base = f"http://127.0.0.1:{server.server_port}/v1/workspaces"

    def post(self, actor, route, body, *, status=200):
        request = Request(f"{self.base}/project/{route}", encode(body).encode(),
                          {"Authorization": f"Bearer {actor}", "Content-Type": "application/json"},
                          method="POST")
        try:
            response = urlopen(request, timeout=3)
        except HTTPError as error:
            response = error
        with response:
            data = json.load(response)
            self.assertEqual(response.status, status, data)
            return data

    def source(self, actor):
        return self.post(actor, "evidence", {"quote": "Observed migration", "source": "log:12",
                                             "scope": "room:state", "evidence_mode": "quote"})["evidence_id"]

    def memory(self, actor, key, assertion, expected=None, depends_on=None):
        body = {"key": key, "assertion": assertion, "scope": "room:state", "kind": "decision",
                "evidence_id": self.source(actor), "allow_declared": True}
        if expected is not None:
            body["expected_revision_id"] = expected
        if depends_on is not None:
            body["depends_on"] = depends_on
        receipt = self.post(actor, "memories", body)
        if receipt.get("state") == "proposed":
            self.post(actor, f"memories/{receipt['revision_id']}/confirm", {})
        return receipt

    def test_state_view_hides_a_state_when_its_evidence_is_withdrawn(self):
        self.post(self.admin, "rooms", {"room_id": "state"})
        self.post(self.admin, "rooms/state/members", {"principal": "alice", "role": "member"})
        source = self.source(self.alice)
        receipt = self.post(self.alice, "memories", {
            "key": "launch", "assertion": "launch on July 1", "scope": "room:state",
            "kind": "decision", "evidence_id": source, "allow_declared": True})
        self.post(self.alice, f"memories/{receipt['revision_id']}/confirm", {})
        before = self.post(self.alice, "states", {"room_id": "state", "key": "launch"})
        self.assertEqual(before["states"][0]["current"]["revision_id"], receipt["revision_id"])
        self.post(self.alice, f"evidence/{source}/withdraw", {})
        after = self.post(self.alice, "states", {"room_id": "state", "key": "launch"})
        self.assertTrue(after["states"] == [] or after["states"][0]["current"] is None)

    @staticmethod
    def launch_state(view):
        return next(item for item in view["states"] if item["key"] == "launch")

    def test_state_view_reports_validity_intervals_and_speaker_beliefs(self):
        self.post(self.admin, "rooms", {"room_id": "state"})
        for principal in ("alice", "bob"):
            self.post(self.admin, "rooms/state/members", {"principal": principal, "role": "member"})
        background = self.memory(self.alice, "background", "background context")
        first = self.memory(self.alice, "launch", "launch on July 1",
                            depends_on=[background["revision_id"]])
        second = self.memory(self.admin, "launch", "launch on July 8", first["revision_id"])

        view = self.post(self.alice, "states", {"room_id": "state"})
        self.assertEqual(len(view["states"]), 2)
        state = self.launch_state(view)
        self.assertEqual(state["current"]["revision_id"], second["revision_id"])
        first_history = next(item for item in state["history"] if item["revision_id"] == first["revision_id"])
        self.assertIsNotNone(first_history["valid_to_seq"])
        self.assertEqual(first_history["valid_to_seq"], state["current"]["valid_from_seq"])
        self.assertEqual(first_history["dependencies"], [background["revision_id"]])

        at_second = self.post(self.alice, "states",
                              {"room_id": "state", "at_seq": first_history["valid_to_seq"]})
        self.assertEqual(self.launch_state(at_second)["current"]["revision_id"], second["revision_id"])
        at_first = self.post(self.alice, "states",
                             {"room_id": "state", "at_seq": first_history["valid_to_seq"] - 1})
        self.assertEqual(self.launch_state(at_first)["current"]["revision_id"], first["revision_id"])

        belief = self.post(self.alice, "states", {"room_id": "state", "principal": "alice"})
        self.assertEqual(self.launch_state(belief)["current"]["revision_id"], first["revision_id"])
        compact = self.post(self.alice, "states", {"room_id": "state", "history": False})
        self.assertTrue(all("history" not in item for item in compact["states"]))

        selected = self.post(self.alice, "states", {"room_id": "state", "keys": ["missing", "launch", "launch"],
                                                    "history": False, "limit": 1})
        self.assertEqual(selected["states"], [{"key": "launch", "current": state["current"]}])
        self.post(self.alice, "states", {"room_id": "state", "key": "launch", "keys": ["launch"]}, status=422)
        self.post(self.bob, "states", {"room_id": "other", "keys": ["launch"]}, status=404)

        self.post(self.admin, f"memories/{second['revision_id']}/withdraw", {})
        withdrawn = self.post(self.alice, "states", {"room_id": "state", "key": "launch"})
        self.assertIsNone(self.launch_state(withdrawn)["current"])

        self.post(self.bob, "states", {"room_id": "other"}, status=404)
        self.post(self.alice, "states", {"room_id": "state", "at_seq": -1}, status=422)

    def test_state_query_uses_old_wording_to_find_the_visible_current_version(self):
        self.post(self.admin, "rooms", {"room_id": "state"})
        self.post(self.admin, "rooms/state/members", {"principal": "alice", "role": "member"})
        self.memory(self.alice, "a-unrelated", "The sprint review moved to Tuesday")
        first = self.memory(self.alice, "z-cutover", "Use the tungsten queue for incoming requests")
        second = self.memory(self.admin, "z-cutover", "Use the cobalt stream now", first["revision_id"])
        earlier = self.post(self.alice, "states", {"room_id": "state", "key": "z-cutover"})["states"][0]["history"][1]

        query = {"room_id": "state", "query": "What was the tungsten queue decision?",
                 "limit": 1, "history": False}
        entry, = self.post(self.alice, "states", query)["states"]
        self.assertEqual(entry["key"], "z-cutover")
        self.assertEqual(entry["current"]["revision_id"], second["revision_id"])
        self.assertEqual(entry["match"], {"kind": "earlier_revision", "revision_id": first["revision_id"]})
        self.assertNotIn("history", entry)
        self.assertNotIn("tungsten", json.dumps(entry))
        schema = next(tool["inputSchema"] for tool in list_tools() if tool["name"] == "memory_state")
        self.assertEqual(schema["properties"]["query"], {"type": "string"})
        bridge = Bridge(self.base.removesuffix("/v1/workspaces"), "project", self.alice)
        self.assertEqual(bridge.call({"name": "memory_state", "arguments": query})["structuredContent"]["states"], [entry])

        historical, = self.post(self.alice, "states", {**query, "at_seq": earlier["valid_from_seq"]})["states"]
        self.assertEqual(historical["current"]["revision_id"], first["revision_id"])
        self.assertEqual(historical["match"]["kind"], "selected_revision")
        future_words = self.post(self.alice, "states", {
            **query, "query": "cobalt stream", "at_seq": earlier["valid_from_seq"],
        })
        self.assertEqual(future_words["states"], [])
        self.assertEqual(self.post(self.alice, "states", {**query, "query": "zirconium"})["states"], [])
        self.post(self.bob, "states", query, status=404)

        self.post(self.admin, f"memories/{first['revision_id']}/withdraw", {})
        self.assertEqual(self.post(self.alice, "states", query)["states"], [])
        selected, = self.post(self.alice, "states", {**query, "query": "cobalt stream"})["states"]
        self.assertEqual(selected["current"]["revision_id"], second["revision_id"])

    def test_state_query_scopes_speaker_belief_and_respects_as_of(self):
        self.post(self.admin, "rooms", {"room_id": "state"})
        self.post(self.admin, "rooms/state/members", {"principal": "alice", "role": "member"})
        first = self.memory(self.alice, "protocol", "Use the opal procedure")
        second = self.memory(self.alice, "protocol", "Use the jasper procedure", first["revision_id"])
        self.memory(self.admin, "protocol", "Use the ruby procedure", second["revision_id"])
        history = self.post(self.alice, "states", {"room_id": "state", "key": "protocol"})["states"][0]["history"]
        at = history[-1]["valid_from_seq"]
        query = {"room_id": "state", "query": "opal", "principal": "alice"}
        now, = self.post(self.alice, "states", query)["states"]
        self.assertEqual(now["current"]["revision_id"], second["revision_id"])
        self.assertEqual({item["author"] for item in now["history"]}, {"alice"})
        previous, = self.post(self.alice, "states", {**query, "at_seq": at})["states"]
        self.assertEqual(previous["current"]["revision_id"], first["revision_id"])
        self.assertEqual([item["revision_id"] for item in previous["history"]], [first["revision_id"]])


if __name__ == "__main__":
    unittest.main()
