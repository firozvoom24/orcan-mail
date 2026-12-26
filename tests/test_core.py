import os
import tempfile
import unittest
from unittest.mock import patch
from orcan.core import db, init, enroll, claim, suppress
from orcan.worker import run_once
from orcan.discovery import discover
import json
from pathlib import Path

class CoreTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.env=patch.dict(os.environ,{"ORCAN_DB":self.temp.name+"/db.sqlite","ORCAN_SEND_ENABLED":"false",
            "ORCAN_DIRECTORY_URL":"","ORCAN_DIRECTORY_FILE":""})
        self.env.start()
        self.addCleanup(self.env.stop)
        init()
        with db() as c:
            c.execute('UPDATE automation SET paused=0')
    def add(self,email="owner@example.com"):
        with db() as c:
            return enroll(c,"Example","https://example.com","opt-in form",email,"confirmed opt-in 123")
    def template(self):
        with db() as c:
            c.execute("UPDATE templates SET subject='Hi', body='Hello' WHERE id=1")
    def test_duplicate(self):
        self.assertTrue(self.add())
        self.assertFalse(self.add("OWNER@example.com"))
        with db() as c:
            self.assertEqual(c.execute("SELECT COUNT(*) FROM outbox").fetchone()[0],1)
    def test_empty_permission(self):
        with db() as c:
            with self.assertRaises(ValueError):
                enroll(c,"Shop","https://example.com","source","a@example.com"," ")
    def test_blank_template(self):
        self.add()
        with db() as c:
            self.assertIsNone(claim(c,20))
    def test_suppression(self):
        self.add()
        self.template()
        with db() as c:
            token=c.execute("SELECT token FROM contacts").fetchone()[0]
            suppress(c,token)
        with db() as c:
            self.assertIsNone(claim(c,20))
            self.assertEqual(c.execute("SELECT status FROM outbox").fetchone()[0],"cancelled")
    def test_limit_and_no_retry(self):
        self.add()
        self.add("other@example.com")
        self.template()
        with db() as c:
            self.assertIsNotNone(claim(c,1))
        with db() as c:
            self.assertIsNone(claim(c,1))
            self.assertEqual(c.execute("SELECT COUNT(*) FROM outbox WHERE status='sending'").fetchone()[0],1)
    def test_sending_disabled(self):
        self.add()
        self.template()
        with patch("orcan.worker.transmit") as tx:
            self.assertFalse(run_once())
            tx.assert_not_called()
    def test_directory_no_enrollment(self):
        file=Path(self.temp.name)/"feed.json"
        file.write_text(json.dumps([{"name":"Shop","website":"https://example.com","is_business":True,"email":"a@example.com"}]))
        with patch.dict(os.environ,{"ORCAN_DIRECTORY_FILE":str(file)}):
            self.assertEqual(discover(),1)
            self.assertEqual(discover(),0)
        with db() as c:
            self.assertEqual(c.execute("SELECT COUNT(*) FROM contacts").fetchone()[0],0)

if __name__=="__main__":
    unittest.main()
