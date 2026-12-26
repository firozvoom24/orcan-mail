"""API and delivery-state integration tests. No real external traffic."""
import os
import tempfile
import unittest
from unittest.mock import patch
from fastapi.testclient import TestClient
from orcan.app import app
from orcan.core import db, enroll, init
from orcan.operations import worker_lock,recover_interrupted
from orcan.settings import save, revision
from orcan.worker import run_once

class OperationsApiTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.env=patch.dict(os.environ,{"ORCAN_DB":self.temp.name+"/data.sqlite3",
          "ORCAN_ADMIN_PASSWORD":"test-admin-password-long","ORCAN_SEND_ENABLED":"false",
          "ORCAN_INTAKE_KEY":"x"*40,"ORCAN_FOLLOWUP_ENABLED":"false","ORCAN_OSM_ENABLED":"false",
          "ORCAN_SEARCH_ENABLED":"false","ORCAN_CONSENT_FILE":""})
        self.env.start()
        self.addCleanup(self.env.stop)
        self.client=TestClient(app)
        self.client.__enter__()
        self.addCleanup(self.client.__exit__,None,None,None)
        self.auth=("admin","test-admin-password-long")
        self.headers={"X-Orcan-Request":"1"}
    def add(self,email="owner@example.com"):
        with db() as c:
            enroll(c,"Shop","","first-party form",email,"confirmed opt-in event")
            return c.execute("SELECT id FROM contacts WHERE email=?",(email,)).fetchone()[0]
    def test_auth_and_security_headers(self):
        self.assertEqual(self.client.get("/api/dashboard").status_code,401)
        page=self.client.get("/",auth=self.auth)
        self.assertEqual(page.status_code,200)
        self.assertIn("script-src 'nonce-",page.headers["content-security-policy"])
        self.assertIn("<script nonce=",page.text)
        self.assertEqual(page.headers["cache-control"],"no-store")
        self.assertEqual(page.headers["x-frame-options"],"DENY")
    def test_public_health_has_no_details(self):
        self.assertEqual(self.client.get("/health").json(),{"status":"ok"})
    def test_write_guard(self):
        self.assertEqual(self.client.put("/api/automation",auth=self.auth,json={"paused":True}).status_code,403)
    def test_pause_cannot_resume_when_master_off(self):
        self.assertEqual(self.client.put("/api/automation",auth=self.auth,headers=self.headers,json={"paused":False}).status_code,409)
    def test_intake_rejects_nonconsent(self):
        data={"name":"Shop","website":"","source":"first-party","email":"owner@example.com","permission_evidence":"source","opted_in":False}
        self.assertEqual(self.client.post("/api/intake",headers={"X-Orcan-Intake-Key":"x"*40},json=data).status_code,422)
        self.assertEqual(self.client.post("/api/intake",json={**data,"opted_in":True}).status_code,403)
        with db() as c:
            self.assertEqual(c.execute("SELECT COUNT(*) FROM outbox").fetchone()[0],0)
    def test_queue_cancel_and_no_retry(self):
        self.add()
        queue=self.client.get("/api/queue?status=queued",auth=self.auth).json()
        self.assertEqual(queue["total"],1)
        item=queue["items"][0]
        self.assertNotIn("token",item)
        url=f"/api/queue/introduction/{item['id']}/cancel"
        self.assertEqual(self.client.post(url,auth=self.auth,headers=self.headers).status_code,200)
        self.assertEqual(self.client.post(url,auth=self.auth,headers=self.headers).status_code,409)
        self.assertEqual(self.client.get("/api/queue?status=cancelled",auth=self.auth).json()["total"],1)
    def test_suppression_is_permanent(self):
        cid=self.add()
        self.assertEqual(self.client.post(f"/api/contacts/{cid}/suppress",auth=self.auth,headers=self.headers).status_code,200)
        self.assertEqual(self.client.get("/api/contacts",auth=self.auth).json()["items"][0]["suppressed"],1)
        with db() as c:
            self.assertFalse(enroll(c,"Shop","","form","owner@example.com","new evidence"))
            self.assertEqual(c.execute("SELECT status FROM outbox").fetchone()[0],"cancelled")
    def test_unsubscribe_one_click(self):
        self.add()
        with db() as c:
            token=c.execute("SELECT token FROM contacts").fetchone()[0]
        self.assertEqual(self.client.get("/unsubscribe/"+token).status_code,200)
        with db() as c:
            self.assertEqual(c.execute("SELECT suppressed FROM contacts").fetchone()[0],0)
        self.assertEqual(self.client.post("/unsubscribe/"+token,data={"List-Unsubscribe":"One-Click"}).status_code,200)
        with db() as c:
            self.assertEqual(c.execute("SELECT suppressed FROM contacts").fetchone()[0],1)
    def test_operations_readiness_and_log(self):
        self.client.put("/api/automation",auth=self.auth,headers=self.headers,json={"paused":True})
        d=self.client.get("/api/operations",auth=self.auth).json()
        self.assertFalse(d["readiness"]["master_send_enabled"])
        self.assertTrue(d["readiness"]["paused"])
        self.assertEqual(d["events"][0]["action"],"pause_sending")
    def test_settings_revision(self):
        with db() as c:
            before=revision(c)
            save(c,{"SMTP_HOST":"smtp.example.com"})
            self.assertEqual(revision(c),before+1)
            self.assertEqual(c.execute("SELECT paused FROM automation").fetchone()[0],1)
    def test_no_fresh_inbox_no_transport(self):
        with patch("orcan.worker.transmit") as tx,patch.dict(os.environ,{"ORCAN_SEND_ENABLED":"true"}):
            self.assertFalse(run_once())
            self.assertFalse(run_once(inbox_fresh=True))
            tx.assert_not_called()
    def test_recover_interrupted_without_retry(self):
        self.add()
        with db() as c:
            c.execute("UPDATE outbox SET status='sending',message_id='<sent@example.com>'")
        with worker_lock():
            self.assertEqual(recover_interrupted(),1)
            self.assertEqual(recover_interrupted(),0)
        with db() as c:
            row=c.execute("SELECT status,error,message_id FROM outbox").fetchone()
            self.assertEqual(tuple(row),("review","interrupted_delivery","<sent@example.com>"))
    @unittest.skipIf(os.name=="nt","POSIX lock assertion")
    def test_single_worker_lock(self):
        with worker_lock():
            with self.assertRaises(RuntimeError):
                with worker_lock():
                    pass
    def test_reject_invalid_queue_filter(self):
        self.assertEqual(self.client.get("/api/queue?kind=bad",auth=self.auth).status_code,422)
    def test_settings_secrets_not_returned(self):
        with patch.dict(os.environ,{"SMTP_PASSWORD":"test-secret-not-for-response"}):
            data=self.client.get("/api/settings",auth=self.auth)
        self.assertNotIn("test-secret-not-for-response",data.text)
        self.assertIs(data.json()["values"]["SMTP_PASSWORD"],True)

if __name__=="__main__":
    unittest.main()
