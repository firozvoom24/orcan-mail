import os
import tempfile
import json
import unittest
from email.message import EmailMessage
from unittest.mock import patch
from orcan.core import db, init, enroll, claim
from orcan.inbox import process_message, approve_draft, deliver_reply, prepare_draft, approved_answer

class InboxTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        env=patch.dict(os.environ,{"ORCAN_DB":self.temp.name+"/test.sqlite3","ORCAN_AUTO_REPLY":"true","ORCAN_AI_DRAFTS":"false"})
        env.start()
        self.addCleanup(env.stop)
        init()
        with db() as c:
            enroll(c,"Offline Shop","","first-party","owner@example.com","confirmed opt-in")
            c.execute("UPDATE outbox SET status='accepted',message_id='<intro@example.com>'")
            c.execute("UPDATE automation SET paused=0,knowledge='Approved product fact',faqs=?",
                      (json.dumps([{"question":"What is Orcan?","answer":"Approved answer."}]),))
    def inbound(self,body="What is Orcan?",sender="owner@example.com",uid=1,linked=True,auto=False):
        msg=EmailMessage()
        msg["From"]=sender
        msg["To"]="sales@example.com"
        msg["Subject"]="Question"
        msg["Message-ID"]=f"<message-{uid}@example.com>"
        if linked:
            msg["In-Reply-To"]="<intro@example.com>"
        if auto:
            msg["Auto-Submitted"]="auto-replied"
        msg.set_content(body)
        with db() as c:
            return process_message(c,"test","1",uid,msg.as_bytes())
    def state(self):
        with db() as c:
            return c.execute("SELECT status FROM inbox ORDER BY id DESC LIMIT 1").fetchone()[0]
    def test_exact_faq(self):
        self.assertTrue(self.inbound())
        self.assertEqual(self.state(),"queued")
        self.assertFalse(self.inbound())
        self.inbound(uid=2)
        self.assertEqual(self.state(),"draft")
    def test_unlinked(self):
        self.inbound(linked=False)
        self.assertEqual(self.state(),"review")
        with db() as c:
            self.assertFalse(approve_draft(c,1,"Reply"))
    def test_auto_message(self):
        self.inbound(auto=True)
        self.assertEqual(self.state(),"ignored")
    def test_unsubscribe_cancels_queue(self):
        self.inbound()
        self.inbound("Please unsubscribe",uid=2,linked=False)
        with db() as c:
            self.assertEqual(c.execute("SELECT suppressed FROM contacts").fetchone()[0],1)
            self.assertEqual(c.execute("SELECT status FROM inbox WHERE uid=1").fetchone()[0],"cancelled")
    def test_ai_draft_requires_approval(self):
        self.inbound("How does it work?")
        with patch.dict(os.environ,{"ORCAN_AI_DRAFTS":"true"}),patch("orcan.inbox.ollama_draft",return_value="Draft answer"):
            self.assertTrue(prepare_draft())
        self.assertEqual(self.state(),"draft")
        with db() as c:
            self.assertTrue(approve_draft(c,1,"Edited answer"))
        self.assertEqual(self.state(),"queued")
    def test_reply_delivery_and_shared_cap(self):
        self.inbound()
        cfg={"SMTP_FROM":"sales@example.com","ORCAN_PUBLIC_URL":"https://example.com","ORCAN_SENDER_FOOTER":"Orcan"}
        with patch("orcan.inbox.make_msgid",return_value="<reply@example.com>"),patch("orcan.worker.transmit") as tx:
            self.assertTrue(deliver_reply(cfg,tx,1))
            self.assertEqual(tx.call_args.args[1]["To"],"owner@example.com")
            self.assertEqual(tx.call_args.args[1]["In-Reply-To"],"<message-1@example.com>")
            self.assertFalse(deliver_reply(cfg,tx,1))
        self.assertEqual(self.state(),"accepted")
    def test_pause(self):
        self.inbound()
        with db() as c:
            c.execute("UPDATE automation SET paused=1")
        with patch("orcan.worker.transmit") as tx:
            self.assertFalse(deliver_reply({},tx,10))
            tx.assert_not_called()
    def test_offline_business(self):
        with db() as c:
            enroll(c,"Another Shop","","first-party","other@example.com","confirmed opt-in")
            self.assertEqual(c.execute("SELECT COUNT(*) FROM businesses").fetchone()[0],2)

if __name__=="__main__":
    unittest.main()
