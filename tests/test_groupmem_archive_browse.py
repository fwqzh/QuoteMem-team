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
