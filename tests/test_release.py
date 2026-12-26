import os
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from email.message import EmailMessage
from orcan.core import db,init,enroll
from orcan.consent import apply_event,sync_file
from orcan.web_discovery import candidates,identify,discover_web
from orcan.inbox import approved_answer,visible_text
from orcan.state import daily_activity,get_state,set_state
from orcan.backup import backup
from orcan.settings import save
import sqlite3

class ReleaseTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        p=patch.dict(os.environ,{"ORCAN_DB":self.temp.name+"/main.sqlite3","ORCAN_CONSENT_FILE":"",
            "ORCAN_SEARCH_ENABLED":"false","ORCAN_SEARCH_ENDPOINT":"","ORCAN_SEARCH_QUERIES":""})
        p.start()
        self.addCleanup(p.stop)
        init()
    def event(self,**overrides):
        return {"event_id":"signup-1","action":"subscribe","name":"Example Shop","website":"",
                "email":"owner@example.com","source":"first-party","permission_evidence":"confirmed form 1",
                "opted_in":True}|overrides
    def test_event_idempotency(self):
        with db() as c:
            e=self.event()
            self.assertEqual(apply_event(c,e),"enrolled")
            self.assertEqual(apply_event(c,e),"already_processed")
            with self.assertRaises(ValueError):
                apply_event(c,self.event(name="Another"))
            self.assertEqual(c.execute("SELECT COUNT(*) FROM outbox").fetchone()[0],1)
    def test_optout_before_subscription(self):
        with db() as c:
            self.assertEqual(apply_event(c,{"event_id":"stop","action":"unsubscribe","email":"owner@example.com"}),"unsubscribed")
            self.assertEqual(apply_event(c,self.event()),"blocked")
            self.assertFalse(enroll(c,"Shop","","form","owner@example.com","confirmed"))
            self.assertEqual(c.execute("SELECT COUNT(*) FROM outbox").fetchone()[0],0)
    def test_optout_existing_contact(self):
        with db() as c:
            apply_event(c,self.event())
            apply_event(c,{"event_id":"stop","action":"unsubscribe","email":"owner@example.com"})
            self.assertEqual(c.execute("SELECT status FROM outbox").fetchone()[0],"cancelled")
            self.assertEqual(c.execute("SELECT suppressed FROM contacts").fetchone()[0],1)
    def test_atomic_feed(self):
        path=Path(self.temp.name)/"events.json"
        path.write_text(json.dumps([self.event(),self.event(event_id="bad",opted_in=False)]))
        with patch.dict(os.environ,{"ORCAN_CONSENT_FILE":str(path)}):
            with self.assertRaises(ValueError):
                sync_file()
        with db() as c:
            self.assertEqual(c.execute("SELECT COUNT(*) FROM contacts").fetchone()[0],0)
    def test_search_candidate_grounding(self):
        rows=candidates({"results":[{"title":"Example Shop","content":"We sell books. Email me at owner@example.com.","url":"https://example.com/?tracking=1"},
            {"title":"Unsafe","content":"x","url":"javascript:alert(1)"}]})
        self.assertEqual(len(rows),1)
        self.assertNotIn("owner@example.com",rows[0]["snippet"])
        self.assertEqual(rows[0]["url"],"https://example.com")
        with patch("orcan.web_discovery.local_json",return_value={"businesses":[{"id":0,"name":"Fake Name"},{"id":0,"name":"Example Shop"},{"id":99,"name":"Unknown"}]}):
            self.assertEqual(identify(rows),[("Example Shop","https://example.com")])
    def test_web_search_no_enrollment_and_rotation(self):
        cfg={"ORCAN_SEARCH_ENABLED":"true","ORCAN_SEARCH_QUERIES":"local stores\nsmall manufacturers","ORCAN_SEARCH_ENDPOINT":"https://example.com/search"}
        with patch.dict(os.environ,cfg),patch("orcan.web_discovery.query_search",return_value=[]) as search,patch("orcan.web_discovery.identify",return_value=[("Shop","https://example.com")]):
            self.assertEqual(discover_web(),1)
            self.assertEqual(discover_web(),0)
            self.assertEqual(search.call_args_list[0].args[1],"local stores")
            self.assertEqual(search.call_args_list[1].args[1],"small manufacturers")
        with db() as c:
            self.assertEqual(c.execute("SELECT COUNT(*) FROM contacts").fetchone()[0],0)
    def test_search_setting_requires_provider(self):
        with db() as c:
            with self.assertRaises(ValueError):
                save(c,{"ORCAN_SEARCH_ENABLED":"true","ORCAN_SEARCH_QUERIES":"businesses"})
    def test_alias(self):
        faq=[{"question":"What is Orcan?","answer":"Approved facts","aliases":["Orcan kya hai?","What does Orcan do?"]}]
        self.assertEqual(approved_answer("Orcan kya hai?",faq),"Approved facts")
        self.assertIsNone(approved_answer("Can I get a discount?",faq))
    def test_html_text_ignores_quotes(self):
        msg=EmailMessage()
        msg.set_content("<html><p>What is Orcan?</p><script>hidden</script><blockquote>unsubscribe</blockquote></html>",subtype="html")
        self.assertEqual(visible_text(msg),"What is Orcan?")
    def test_health_and_backup(self):
        with db() as c:
            apply_event(c,self.event())
        set_state(stage="idle",last_success="sample")
        with db() as c:
            self.assertEqual(get_state(c)["stage"],"idle")
            self.assertEqual(daily_activity(c)[-1]["businesses"],1)
        dest=Path(self.temp.name)/"backup.sqlite3"
        backup(dest)
        with sqlite3.connect(dest) as c:
            self.assertEqual(c.execute("SELECT COUNT(*) FROM contacts").fetchone()[0],1)
        with self.assertRaises(FileExistsError):
            backup(dest)

if __name__=="__main__":
    unittest.main()
