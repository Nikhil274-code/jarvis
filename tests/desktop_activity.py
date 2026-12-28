"""No real model, network calls, saved details, microphone or desktop actions."""
import sys, unittest, threading
from pathlib import Path
from datetime import date
from types import SimpleNamespace
from unittest.mock import patch
from collections import deque
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from jarvis import tasks, console
from jarvis.tools import flights
from jarvis.tools.registry import ToolResult
from jarvis.brain.base import ToolCall
from jarvis.ui import events

class Activity(unittest.TestCase):
    def setUp(self):
        self.pool=tasks.Tasks()
        self.enterContext(patch.object(tasks,"TASKS",self.pool))
        self.send=self.enterContext(patch.object(events,"desk"))
        self.desk=object.__new__(console.Desk)
        self.desk.agent=SimpleNamespace(memory=SimpleNamespace(recent_facts=lambda:["Prefers nonstop", "password secret"]))
        self.desk.current=None
        self.desk._change=threading.Condition()
        self.desk._activity=deque(maxlen=20)
        self.desk.idle=SimpleNamespace(loaded=False)
        self.desk.mic=SimpleNamespace(paused=threading.Event())

    def test_outcomes(self):
        for status,want in [('partial','PARTIALLY_COMPLETED'),('unconfirmed','UNKNOWN_AFTER_DISPATCH'),
                           ('verified','VERIFIED'),('returned','RETURNED'),('blocked','FAILED')]:
            job=self.pool.start("lookup",lambda:ToolResult("result",status=status))
            self.assertTrue(job.over.wait(2))
            self.assertEqual(self.pool.outcomes()[0]['state'],want)

    def test_failure_after_progress(self):
        def work():
            tasks.current().step("first step")
            raise ValueError("failure")
        job=self.pool.start("lookup",work)
        self.assertTrue(job.over.wait(2))
        self.assertEqual(self.pool.outcomes()[0]['state'],"PARTIALLY_COMPLETED")

    def test_queued_cancel(self):
        with patch.object(tasks,"WORKERS",0):
            job=self.pool.start("lookup",lambda:None)
            self.pool.cancel(job)
        self.assertEqual(self.pool.outcomes()[0]["state"],"CANCELLED")

    def test_privacy(self):
        self.desk.on({"do":"status"})
        self.assertNotIn("Prefers",str(self.send.call_args))
        self.desk.on({"do":"personal","token":"one","section":"memory"})
        data=self.send.call_args.kwargs["personal"]
        self.assertEqual(data["token"],"one")
        self.assertNotIn("secret",str(data))
        self.assertIn("Prefers nonstop",data["items"])

    def test_fares(self):
        flight=flights.Flight(12480,"rupees","Example Air",0,"8:40 AM","10:55 AM",520,655,False,225,"3 h 45 min","")
        with patch.object(flights,"collect",return_value=[flight]),patch.object(flights.research,"remember"),patch.object(flights,"flight_day",return_value=date(2027,2,12)),patch.dict(flights._last,clear=False):
            result=flights.find_flights("Delhi","Dubai","12 February",return_day="15 February")
        self.assertEqual(len(result.flight_summary),2)
        self.assertEqual(result.flight_summary[1]["route"],"Dubai → Delhi")
        self.assertIn("12,480",result.flight_summary[0]["fares"][0])
        self.desk.after(ToolCall("find_flights",{}),result)
        self.desk.on({"do":"personal","token":"two","section":"history"})
        self.assertEqual(self.send.call_args.kwargs["personal"]["items"][0]["flights"],result.flight_summary)

    def test_no_fabricated_fare(self):
        data=flights._with_route(flights._say([],{},1),"Delhi","Dubai",date.today()).flight_summary[0]
        self.assertEqual(data["fares"],[])
        self.assertIn("couldn't",data["note"])

    def test_history_not_in_status(self):
        job=self.pool.start("lookup",lambda:ToolResult("private",flight_summary=[{"route":"sensitive"}]))
        self.assertTrue(job.over.wait(2))
        self.desk.on({"do":"status"})
        self.assertNotIn("sensitive",str(self.send.call_args))
        self.assertEqual(self.send.call_args.kwargs["status"]["receipts"],[{"id":job.id,"state":"RETURNED"}])

if __name__=="__main__":
    unittest.main()
