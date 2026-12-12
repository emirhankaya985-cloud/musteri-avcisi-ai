import io
import unittest
from urllib.parse import urlencode
from leadhunter.inbound_interest import serve

class InterestTests(unittest.TestCase):
    def call(self, fields=None, origin="https://test.invalid", store=None):
        cfg={"INTEREST_PUBLIC_ORIGIN":"https://test.invalid","INTEREST_DATABASE_URL":"test"}
        raw=urlencode(fields or {}).encode()
        env={"REQUEST_METHOD":"GET" if fields is None else "POST",
             "PATH_INFO":"/" if fields is None else "/interest",
             "HTTP_ORIGIN":origin,"CONTENT_TYPE":"application/x-www-form-urlencoded",
             "CONTENT_LENGTH":str(len(raw)),"wsgi.input":io.BytesIO(raw)}
        return serve(env,lambda status,body,html=False:(status,body),cfg,
                     store=store or (lambda service,cfg: True))
    def test_form(self):
        status,body=self.call()
        self.assertTrue(status.startswith("200"))
        self.assertNotIn('name="email"',body)
        self.assertNotIn('name="phone"',body)
    def test_valid(self):
        seen=[]
        status,_=self.call({"service":"website","website":""},store=lambda s,c:seen.append(s) or True)
        self.assertTrue(status.startswith("201"))
        self.assertEqual(seen,["website"])
    def test_rejects_extra_data_and_wrong_origin(self):
        self.assertTrue(self.call({"service":"website","website":"","email":"test@example.invalid"})[0].startswith("400"))
        self.assertTrue(self.call({"service":"website","website":""},origin="https://other.invalid")[0].startswith("403"))
        self.assertTrue(self.call({"service":"website","website":"bot"})[0].startswith("400"))
    def test_limit(self):
        self.assertTrue(self.call({"service":"automation","website":""},store=lambda s,c:False)[0].startswith("429"))
