import unittest
from email.message import EmailMessage
from orcan.design import PRESETS,html_email,add_branded_alternative,LOGO

class CampaignTemplateTests(unittest.TestCase):
    def test_complete_branded_presets(self):
        self.assertEqual(len(PRESETS),6)
        for p in PRESETS:
            self.assertIn("Orcan AI Commerce",p["body"])
            self.assertIn("https://orcanaicommerce.in/",p["body"])
            self.assertIn("{{business_name}}",p["body"])
            self.assertTrue(p["offer"])
            self.assertGreaterEqual(len(p["features"]),3)
            html=html_email(p["body"],p["id"],"Sender & team","https://example.com/unsubscribe/1")
            self.assertIn("cid:orcan-logo",html)
            self.assertIn("https://orcanaicommerce.in/",html)
            self.assertIn("Unsubscribe",html)
            self.assertIn(p["headline"],html)
    def test_inline_logo_and_plain_text(self):
        msg=EmailMessage()
        msg.set_content("Plain alternative")
        add_branded_alternative(msg,"Hi <script>alert(1)</script>","signature","Sender","https://example.com/unsubscribe/token")
        self.assertEqual(msg.get_content_type(),"multipart/alternative")
        self.assertEqual(msg.get_body(preferencelist=("plain",)).get_content().strip(),"Plain alternative")
        html=msg.get_body(preferencelist=("html",)).get_content()
        self.assertIn("&lt;script&gt;",html)
        self.assertNotIn("<script>",html)
        images=[part for part in msg.walk() if part.get_content_type()=="image/png"]
        self.assertEqual(len(images),1)
        self.assertEqual(images[0].get_payload(decode=True),LOGO.read_bytes())
        self.assertIn("cid:"+images[0]["Content-ID"].strip("<>"),html)

if __name__=="__main__":
    unittest.main()
