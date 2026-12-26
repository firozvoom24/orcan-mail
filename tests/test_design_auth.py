import os,tempfile,unittest
from unittest.mock import patch
from fastapi.testclient import TestClient
from orcan.app import app
from orcan.core import db,enroll,claim
from orcan.design import PRESETS,html_email
class DesignAuthTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        env=patch.dict(os.environ,{"ORCAN_DB":self.tmp.name+"/db.sqlite3","ORCAN_ADMIN_PASSWORD":"test-admin-password-long","ORCAN_SEND_ENABLED":"false"})
        env.start()
        self.addCleanup(env.stop)
        self.client=TestClient(app)
        self.client.__enter__()
        self.addCleanup(self.client.__exit__,None,None,None)
        self.headers={"X-Orcan-Request":"1"}
    def test_login_logout(self):
        self.assertEqual(self.client.get("/").status_code,200)
        self.assertEqual(self.client.get("/api/dashboard").status_code,401)
        r=self.client.post("/api/session/login",headers=self.headers,json={"username":"admin","password":"test-admin-password-long"})
        self.assertEqual(r.status_code,200)
        self.assertIn("httponly",r.headers["set-cookie"].lower())
        self.assertEqual(self.client.get("/api/dashboard").status_code,200)
        self.assertEqual(self.client.post("/api/session/logout",headers=self.headers).status_code,200)
        self.assertEqual(self.client.get("/api/dashboard").status_code,401)
    def test_design_save_claim(self):
        auth=("admin","test-admin-password-long")
        d={"subject":"Hello","body":"Welcome","style":"growth"}
        self.assertEqual(self.client.put("/api/template",headers=self.headers,auth=auth,json=d).status_code,200)
        self.assertEqual(self.client.get("/api/dashboard",auth=auth).json()["template"],d)
        with db() as c:
            enroll(c,"Sample","","form","sample@example.com","confirmed opt-in")
            c.execute("UPDATE automation SET paused=0")
        with db() as c:
            self.assertEqual(claim(c,20)["style"],"growth")
    def test_safe_designs(self):
        self.assertEqual(len(PRESETS),6)
        for p in PRESETS:
            h=html_email("<script>alert(1)</script>",p["id"],"Sender & team","https://example.com/unsubscribe/token")
            self.assertIn(p["headline"],h)
            self.assertNotIn("<script>",h)
            self.assertIn("&lt;script&gt;",h)
            self.assertIn("Unsubscribe",h)
if __name__=="__main__":
    unittest.main()
