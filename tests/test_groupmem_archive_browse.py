import json
import unittest

from examples.groupmem_archive_browse import BrowseSession, Limits, browse, reader_evidence
from examples.groupmem_decision_timeline import DecisionTimeline
from examples.groupmem_evidence_inquiry import ArchiveCatalog


class ArchiveBrowseTest(unittest.TestCase):
    def setUp(self):
        data = {"Ops":[
            {"msg_node":"Msg_1","timestamp":"2026-06-01T11:00:00","author":"Sam","role":"Lead",
             "phase_name":"Deployment","content":"We agreed to freeze the registry on Friday."},
            {"msg_node":"Msg_2","timestamp":"2026-06-02T11:00:00","author":"Pat","role":"Owner",
             "phase_name":"Deployment","content":"Instead, the registry freeze moves to Monday.","reply_to":"Msg_1"},
        ]}
        self.archive=ArchiveCatalog(data)
        self.timeline=DecisionTimeline(data)

    def test_citations_require_opening_the_visible_original(self):
        session=BrowseSession(self.archive,self.timeline,[],len,Limits())
        self.assertIn("visible source ID",session.execute("open_sources",'{"ids":["Msg_2"]}'))
        self.assertIn("Msg_2",session.execute("search_messages",'{"query":"registry freeze","phase":"Deployment"}'))
        payload='{"answer":"Monday","citations":[{"id":"Msg_2","quote":"registry freeze moves to Monday"}]}'
        self.assertEqual(session.report(payload)["quotes"],[])
        self.assertIn("Monday",session.execute("open_sources",'{"ids":["Msg_2"]}'))
        self.assertEqual(session.report(payload)["quotes"],[{"id":"Msg_2","quote":"registry freeze moves to Monday"}])
        self.assertEqual(session.report(payload.replace("moves","moved"))["quotes"],[])

    def test_tools_return_originals_for_the_regular_reader(self):
        def turn(history,tools,allow,step):
            if step==2:
                return {"role":"assistant","content":'{"answer":"Monday","citations":[{"id":"Msg_2","quote":"registry freeze moves to Monday"}]}'}
            args=({"query":"registry freeze","phase":"Deployment"} if step==0 else {"ids":["Msg_2"]})
            name="search_messages" if step==0 else "open_sources"
            return {"role":"assistant","tool_calls":[{"id":f"call_{step}","function":{"name":name,"arguments":json.dumps(args)}}]}
        initial=["First shared passage","Second shared passage","Third shared passage"]
        result=browse(self.archive,self.timeline,"When is the Deployment registry freeze?","Sam",initial,turn,len)
        self.assertEqual(result["calls"],2)
        self.assertEqual(result["answer"],"Monday")
        packed=reader_evidence(initial,result,lambda values:len("\n".join(values)),4000)
        self.assertEqual(packed[:3],initial)
        self.assertIn("Instead, the registry freeze moves to Monday.",packed[3])

    def test_scope_pages_require_a_visible_start_and_keep_the_room_and_phase(self):
        data = {"Ops": [
            {"msg_node": "Msg_1", "timestamp": "2026-06-01T11:00:00", "author": "Sam", "role": "Lead",
             "phase_name": "Deployment", "content": "The registry mentioned a Friday freeze."},
            {"msg_node": "Msg_2", "timestamp": "2026-06-02T11:00:00", "author": "Pat", "role": "Owner",
             "phase_name": "Deployment", "content": "The registry freeze moves to Monday."},
            {"msg_node": "Msg_3", "timestamp": "2026-06-03T11:00:00", "author": "Sam", "role": "Lead",
             "phase_name": "Support", "content": "Another phase has a different freeze."},
        ], "Other": [
            {"msg_node": "Msg_4", "timestamp": "2026-06-02T11:00:00", "author": "Sam", "role": "Lead",
             "phase_name": "Deployment", "content": "Another room uses a Thursday freeze."},
        ]}
        archive = ArchiveCatalog(data)
        initial = [archive.index.by_node["Msg_2"].render()]
        session = BrowseSession(archive, DecisionTimeline(data), initial, len, Limits(), page_tokens=175)
        hidden = session.execute("read_scope_page", '{"anchor":"Msg_4"}')
        self.assertIn("visible source ID", hidden)
        first = session.execute("read_scope_page", '{"anchor":"Msg_2","offset":-1}')
        self.assertIn("Msg_1", first)
        self.assertNotIn("Msg_2", first)
        self.assertIn("Next cursor: page-1", first)
        last = session.execute("read_scope_page", '{"cursor":"page-1"}')
        self.assertIn("Msg_2", last)
        self.assertIn("End of discussion.", last)
        self.assertNotIn("Msg_3", last)
        self.assertNotIn("Msg_4", last)
        self.assertIn("visible source ID", session.execute("read_scope_page", '{"cursor":"page-99"}'))

    def test_browse_can_read_and_cite_an_original_from_a_scope_page(self):
        initial = [self.archive.index.by_node["Msg_1"].render()]

        def turn(history, tools, allow, step):
            self.assertIn("read_scope_page", [tool["function"]["name"] for tool in tools])
            if step == 0:
                return {"role": "assistant", "tool_calls": [{"id": "call_page", "function": {
                    "name": "read_scope_page", "arguments": '{"anchor":"Msg_1"}',
                }}]}
            self.assertIn("Msg_2", history[-1]["content"])
            return {"role": "assistant", "content": json.dumps({"answer": "Monday", "citations": [
                {"id": "Msg_2", "quote": "the registry freeze moves to Monday"},
            ]})}

        result = browse(self.archive, self.timeline, "When is the registry freeze?", "Sam", initial,
                        turn, len, page_tokens=2500)
        self.assertEqual(result["quotes"], [{"id": "Msg_2", "quote": "the registry freeze moves to Monday"}])

    def test_contextual_search_returns_citable_originals_in_one_tool_call(self):
        def turn(history, tools, allow, step):
            if step == 0:
                return {"role": "assistant", "tool_calls": [{"id": "call_search", "function": {
                    "name": "search_messages", "arguments": '{"query":"registry freeze","phase":"Deployment"}',
                }}]}
            self.assertIn("Search match:", history[-1]["content"])
            self.assertIn("We agreed to freeze the registry on Friday.", history[-1]["content"])
            return {"role": "assistant", "content": json.dumps({"answer": "Monday", "citations": [
                {"id": "Msg_2", "quote": "the registry freeze moves to Monday"},
            ]})}

        result = browse(self.archive, self.timeline, "Which day is the registry freeze?", "Sam", [],
                        turn, len, context_tokens=2500)
        self.assertEqual(result["calls"], 1)
        self.assertEqual(result["quotes"], [{"id": "Msg_2", "quote": "the registry freeze moves to Monday"}])
