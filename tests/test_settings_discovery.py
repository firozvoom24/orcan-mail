import os
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from cryptography.fernet import Fernet
from orcan.core import db, init
from orcan.settings import save, snapshot, bbox
from orcan.discovery import discover_osm, run_discovery

class SettingsDiscoveryTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.env=patch.dict(os.environ,{"ORCAN_DB":self.temp.name+"/db.sqlite",
            "ORCAN_SETTINGS_KEY":Fernet.generate_key().decode(),
            "ORCAN_OSM_FILE":"","ORCAN_OSM_ENDPOINT":"","ORCAN_OSM_ENABLED":"false",
            "ORCAN_DIRECTORY_URL":"","ORCAN_DIRECTORY_FILE":"",
            "SMTP_PASSWORD":"","IMAP_PASSWORD":""})
        self.env.start()
        self.addCleanup(self.env.stop)
        init()

    def test_encrypted_password(self):
        with db() as c:
            c.execute("UPDATE automation SET paused=0")
            save(c,{"SMTP_PASSWORD":"test-only-secret","SMTP_HOST":"smtp.example.com"})
            stored=c.execute("SELECT value FROM settings WHERE key='SMTP_PASSWORD'").fetchone()[0]
            self.assertNotIn("test-only-secret",stored)
            self.assertEqual(snapshot(c)["SMTP_PASSWORD"],True)
            self.assertEqual(snapshot(c,True)["SMTP_PASSWORD"],"test-only-secret")
            self.assertEqual(c.execute("SELECT paused FROM automation").fetchone()[0],1)
            save(c,{"SMTP_PASSWORD":""})
            self.assertEqual(snapshot(c,True)["SMTP_PASSWORD"],"test-only-secret")

    def test_invalid_settings(self):
        with db() as c:
            for patch_values in ({"SMTP_SECURITY":"plain"},{"ORCAN_PUBLIC_URL":"http://example.com"},{"ORCAN_DAILY_LIMIT":"1001"},{"ORCAN_OSM_ENABLED":"true"},{"UNKNOWN":"x"}):
                with self.assertRaises(ValueError):
                    save(c,patch_values)

    def test_bbox(self):
        self.assertEqual(bbox("22.6,75.8,22.8,76.0"),(22.6,75.8,22.8,76.0))
        for area in ("0,0,10,10","90,0,91,1","1,1,0,0","nan,0,1,1","x"):
            with self.assertRaises(ValueError):
                bbox(area)

    def test_osm_discovery_no_email_enrollment(self):
        file=Path(self.temp.name)/"map.json"
        file.write_text(json.dumps({"elements":[
            {"type":"node","id":1,"tags":{"name":"Example Shop","shop":"clothes","contact:email":"owner@example.com"}},
            {"type":"node","id":2,"tags":{"name":"Example Shop","shop":"clothes"}},
            {"type":"way","id":3,"tags":{"name":"Example Office","office":"company","website":"https://example.com"}},
            {"type":"node","id":4,"tags":{"name":"Not a business","amenity":"school"}}]}))
        with patch.dict(os.environ,{"ORCAN_OSM_FILE":str(file),"ORCAN_OSM_ENABLED":"true"}):
            self.assertEqual(run_discovery(),3)
            self.assertEqual(run_discovery(),0)
        with db() as c:
            self.assertEqual(c.execute("SELECT COUNT(*) FROM businesses").fetchone()[0],3)
            self.assertEqual(c.execute("SELECT COUNT(*) FROM contacts").fetchone()[0],0)
            self.assertEqual(c.execute("SELECT COUNT(*) FROM outbox").fetchone()[0],0)
            self.assertEqual(c.execute("SELECT COUNT(*) FROM discovery_runs").fetchone()[0],2)

    def test_osm_error_is_logged(self):
        with patch.dict(os.environ,{"ORCAN_OSM_FILE":"/nonexistent/orcan-map.json","ORCAN_OSM_ENABLED":"true"}):
            self.assertEqual(run_discovery(),0)
        with db() as c:
            self.assertEqual(c.execute("SELECT status FROM discovery_runs").fetchone()[0],"error")

if __name__=="__main__":
    unittest.main()
