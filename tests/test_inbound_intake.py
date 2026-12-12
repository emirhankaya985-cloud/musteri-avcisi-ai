import io
import unittest
from urllib.parse import urlencode
from leadhunter.inbound_intake import application

CONFIG = {"INBOUND_ENABLED":"true","INBOUND_PUBLIC_ORIGIN":"https://example.invalid",
          "INBOUND_PRIVACY_NOTICE":"Synthetic test notice", "INBOUND_NOTICE_VERSION":"test",
          "INBOUND_DATABASE_URL":"test-only"}

class InboundTests(unittest.TestCase):
    def request(self, fields=None, origin="https://example.invalid", config=None, store=None):
        out = {}
        raw = urlencode(fields or {}).encode()
        def start(status, headers):
            out.update(status=status, headers=dict(headers))
        env = {"REQUEST_METHOD":"GET" if fields is None else "POST",
               "PATH_INFO":"/" if fields is None else "/request",
               "HTTP_ORIGIN":origin,"CONTENT_LENGTH":str(len(raw)),
               "CONTENT_TYPE":"application/x-www-form-urlencoded","wsgi.input":io.BytesIO(raw)}
        out["body"] = b"".join(application(env,start,config=CONFIG if config is None else config,
                                         store=store or (lambda e,s: True))).decode()
        return out

    def valid(self):
        return {"email":"test@example.invalid","service":"website","website":"","request_ack":"yes"}

    def test_disabled_default(self):
        self.assertTrue(self.request(config={})["status"].startswith("503"))

    def test_form_has_no_tracking_or_marketing_permission(self):
        result = self.request()
        self.assertTrue(result["status"].startswith("200"))
        self.assertIn("genel reklam", result["body"])
        self.assertEqual(result["headers"]["Cache-Control"],"no-store")

    def test_preview_has_no_form_and_rejects_submission(self):
        config = {"INBOUND_PREVIEW":"true","INBOUND_ENABLED":"false"}
        page = self.request(config=config)
        self.assertTrue(page["status"].startswith("200"))
        self.assertNotIn("<form",page["body"])
        self.assertTrue(self.request(self.valid(),config=config)["status"].startswith("503"))

    def test_valid_request(self):
        saved = []
        result = self.request(self.valid(),store=lambda e,s: saved.append((e,s)) or True)
        self.assertTrue(result["status"].startswith("201"))
        self.assertEqual(saved,[("test@example.invalid","website")])
        self.assertNotIn("test@example.invalid",result["body"])

    def test_invalid_requests_never_store(self):
        def forbidden(*args):
            self.fail("Unexpected storage")
        for fields,origin,code in [
            (self.valid(),"https://other.invalid","403"),
            ({**self.valid(),"website":"bot"},"https://example.invalid","400"),
            ({**self.valid(),"request_ack":"no"},"https://example.invalid","400"),
            ({**self.valid(),"email":"invalid"},"https://example.invalid","400"),
            ({**self.valid(),"marketing":"yes"},"https://example.invalid","400")]:
            self.assertTrue(self.request(fields,origin,store=forbidden)["status"].startswith(code))

    def test_limit_and_failure(self):
        self.assertTrue(self.request(self.valid(),store=lambda e,s: False)["status"].startswith("429"))
        def fail(*args):
            raise RuntimeError("private credential")
        result = self.request(self.valid(),store=fail)
        self.assertTrue(result["status"].startswith("503"))
        self.assertNotIn("credential",result["body"])
