import os
import tempfile
import unittest
from unittest.mock import patch, MagicMock
from email.message import EmailMessage
from email.parser import BytesParser
from email import policy
from orcan.core import db,init,enroll,suppress,attempts_today
from orcan.followup import schedule,deliver_followup
from orcan.inbox import process_message
from orcan.delivery_status import handle_dsn
from orcan.connections import check
from orcan.settings import save

class FollowupTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        env=patch.dict(os.environ,{"ORCAN_DB":self.temp.name+"/db.sqlite3",
            "ORCAN_FOLLOWUP_ENABLED":"true","ORCAN_FOLLOWUP_DAYS":"4",
            "ORCAN_FOLLOWUP_SUBJECT":"Hello {{business_name}}","ORCAN_FOLLOWUP_BODY":"Approved reminder"})
        env.start()
        self.addCleanup(env.stop)
        init()
        with db() as c:
            enroll(c,"Shop","","form","owner@example.com","confirmed marketing opt-in")
            c.execute("UPDATE outbox SET status='accepted',message_id='<intro@example.com>'")
            c.execute("UPDATE automation SET paused=0")
        self.cfg={"SMTP_FROM":"sales@example.com","ORCAN_PUBLIC_URL":"https://example.com","ORCAN_SENDER_FOOTER":"Orcan"}
    def queue(self):
        with db() as c:
            self.assertTrue(schedule(c,1))
            self.assertFalse(schedule(c,1))
            c.execute("UPDATE followups SET due_at='2000-01-01T00:00:00+00:00'")
    def state(self):
        with db() as c:
            return c.execute("SELECT status FROM followups WHERE id=1").fetchone()[0]
    def test_only_after_accepted_and_due(self):
        with db() as c:
            c.execute("UPDATE outbox SET status='review'")
            self.assertFalse(schedule(c,1))
            c.execute("UPDATE outbox SET status='accepted'")
            self.assertTrue(schedule(c,1))
        tx=MagicMock()
        self.assertFalse(deliver_followup(self.cfg,tx,20,inbox_fresh=True))
        tx.assert_not_called()
    def test_fresh_inbox_and_shared_limit(self):
        self.queue()
        tx=MagicMock()
        self.assertFalse(deliver_followup(self.cfg,tx,20))
        self.assertTrue(deliver_followup(self.cfg,tx,20,inbox_fresh=True))
        self.assertEqual(tx.call_args.args[1]["In-Reply-To"],"<intro@example.com>")
        self.assertEqual(tx.call_args.args[1]["To"],"owner@example.com")
        self.assertEqual(self.state(),"accepted")
        self.assertFalse(deliver_followup(self.cfg,tx,20,inbox_fresh=True))
        with db() as c:
            self.assertEqual(attempts_today(c),1)
    def test_any_reply_stops_reminder(self):
        self.queue()
        msg=EmailMessage()
        msg["From"]="owner@example.com"
        msg["To"]="sales@example.com"
        msg["Subject"]="Thank you"
        msg["Message-ID"]="<reply@example.com>"
        msg.set_content("Thanks!")
        with db() as c:
            process_message(c,"test","1",1,msg.as_bytes())
        self.assertEqual(self.state(),"cancelled")
    def test_unsubscribe_stops_reminder(self):
        self.queue()
        with db() as c:
            suppress(c,c.execute("SELECT token FROM contacts").fetchone()[0])
        self.assertEqual(self.state(),"cancelled")
    def test_disable_stops_reminder(self):
        self.queue()
        with db() as c:
            save(c,{"ORCAN_FOLLOWUP_ENABLED":"false"})
        self.assertEqual(self.state(),"cancelled")
    def dsn(self,address="owner@example.com",mid="<intro@example.com>",action="failed",status="5.1.1"):
        raw=(
            "From: mailer-daemon@example.com\r\n"
            "To: sales@example.com\r\n"
            "Subject: Delivery status\r\n"
            "MIME-Version: 1.0\r\n"
            "Content-Type: multipart/report; report-type=delivery-status; boundary=b\r\n\r\n"
            "--b\r\nContent-Type: text/plain\r\n\r\nDelivery report\r\n"
            "--b\r\nContent-Type: message/delivery-status\r\n\r\n"
            "Reporting-MTA: dns; example.com\r\n"
            "Original-Message-ID: "+mid+"\r\n\r\n"
            "Final-Recipient: rfc822; "+address+"\r\nAction: "+action+"\r\nStatus: "+status+"\r\n\r\n"
            "--b--\r\n")
        return BytesParser(policy=policy.default).parsebytes(raw.encode())
    def test_matched_permanent_bounce(self):
        self.queue()
        with db() as c:
            self.assertTrue(handle_dsn(c,self.dsn()))
            self.assertEqual(c.execute("SELECT suppressed FROM contacts").fetchone()[0],1)
            self.assertEqual(c.execute("SELECT status FROM outbox").fetchone()[0],"bounced")
        self.assertEqual(self.state(),"cancelled")
    def test_unknown_dsn_no_suppression(self):
        self.queue()
        with db() as c:
            self.assertFalse(handle_dsn(c,self.dsn(mid="<wrong@example.com>")))
            self.assertFalse(handle_dsn(c,self.dsn(address="other@example.com")))
            self.assertEqual(c.execute("SELECT suppressed FROM contacts").fetchone()[0],0)
        self.assertEqual(self.state(),"queued")
    def test_delayed_dsn_cancels_without_suppression(self):
        self.queue()
        with db() as c:
            self.assertTrue(handle_dsn(c,self.dsn(action="delayed",status="4.2.0")))
            self.assertEqual(c.execute("SELECT suppressed FROM contacts").fetchone()[0],0)
        self.assertEqual(self.state(),"cancelled")

class ConnectionTests(unittest.TestCase):
    def test_smtp_login_no_send(self):
        cfg={"SMTP_HOST":"smtp.example.com","SMTP_PORT":"587","SMTP_SECURITY":"starttls","SMTP_USERNAME":"user","SMTP_PASSWORD":"test"}
        with patch("orcan.connections.smtplib.SMTP") as smtp:
            instance=smtp.return_value.__enter__.return_value
            self.assertTrue(check(cfg,"smtp")["ok"])
            instance.starttls.assert_called_once()
            instance.login.assert_called_once_with("user","test")
            instance.send_message.assert_not_called()
    def test_missing_settings(self):
        self.assertFalse(check({},"smtp")["ok"])
        self.assertFalse(check({},"imap")["ok"])

if __name__=="__main__":
    unittest.main()
