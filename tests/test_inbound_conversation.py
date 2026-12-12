import io
import unittest
from urllib.parse import urlencode
from leadhunter.inbound_interest import serve, ticket_hash

class ConversationTests(unittest.TestCase):
    def call(self,path,fields,**kw):
        cfg={"INTEREST_PUBLIC_ORIGIN":"https://test.invalid","INTEREST_DATABASE_URL":"test"}
        raw=urlencode(fields).encode()
        env={"REQUEST_METHOD":"POST","PATH_INFO":path,"HTTP_ORIGIN":"https://test.invalid",
             "CONTENT_TYPE":"application/x-www-form-urlencoded","CONTENT_LENGTH":str(len(raw)),
             "wsgi.input":io.BytesIO(raw)}
        return serve(env,lambda status,body,html=False:(status,body),cfg,**kw)
    def test_open(self):
        code="A"*43
        seen=[]
        status,body=self.call("/conversation",{"service":"website","question":"price","website":""},
                              create_ticket=lambda s,q,c:seen.append((s,q)) or code)
        self.assertTrue(status.startswith("201"))
        self.assertIn(code,body)
        self.assertEqual(seen,[("website","price")])
    def test_read(self):
        code="B"*43
        status,body=self.call("/conversation-status",{"token":code},lookup_ticket=lambda t,c:{"service":"website","question":"price","reply":"available"})
        self.assertTrue(status.startswith("200"))
        self.assertIn("olumlu",body)
        self.assertNotIn(code,body)
    def test_reject_contact_and_invalid_code(self):
        self.assertTrue(self.call("/conversation",{"service":"website","question":"price","website":"","email":"bad"})[0].startswith("400"))
        self.assertTrue(self.call("/conversation-status",{"token":"short"})[0].startswith("400"))
        self.assertTrue(self.call("/conversation-status",{"token":"A"*43},lookup_ticket=lambda t,c:None)[0].startswith("404"))
    def test_hash(self):
        self.assertEqual(len(ticket_hash("A"*43)),64)
        self.assertNotEqual(ticket_hash("A"*43),ticket_hash("B"*43))
