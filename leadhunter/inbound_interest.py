"""Contact-free service interest form. Only daily aggregate counts are saved."""
import json
import os
import hashlib
import re
import secrets
from urllib.parse import parse_qs, urlsplit
from urllib.request import Request, build_opener, HTTPRedirectHandler

SERVICES = {"website":"Web sitesi", "whatsapp":"WhatsApp otomasyonu",
            "automation":"İşletme otomasyonu"}
QUERY = """INSERT INTO inbound_interest.daily_requests(day,service,request_count)
VALUES ((now() AT TIME ZONE 'Europe/Istanbul')::date,$1,1)
ON CONFLICT(day,service) DO UPDATE SET request_count=inbound_interest.daily_requests.request_count+1
WHERE inbound_interest.daily_requests.request_count<100 RETURNING request_count"""


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def db_query(query, params, cfg):
    dsn = cfg["INTEREST_DATABASE_URL"]
    host = urlsplit(dsn).hostname
    if not host or not host.endswith(".neon.tech"):
        raise ValueError("Invalid database host")
    request = Request("https://"+host+"/sql", data=json.dumps(
        {"query":query,"params":params}).encode(), headers={
        "Content-Type":"application/json", "Neon-Connection-String":dsn,
        "Neon-Raw-Text-Output":"true"}, method="POST")
    with build_opener(NoRedirect()).open(request, timeout=12) as response:
        result=json.load(response)
    return result["rows"]


QUESTIONS = {"price":"Fiyat bilgisi", "scope":"Hizmet kapsamı", "timing":"Teslim süresi"}
REPLIES = {"pending":"Talebiniz alındı; işletme sahibi henüz yanıtlamadı.",
           "reviewing":"Talebiniz inceleniyor.",
           "available":"İstediğiniz hizmet için ön değerlendirme olumlu.",
           "unavailable":"Bu talebi şu anda karşılayamıyoruz.",
           "details_needed":"Hizmet gereksiniminin netleşmesi gerekiyor."}
TOKEN = re.compile(r"[A-Za-z0-9_-]{43}")

def record_interest(service,cfg):
    return len(db_query(QUERY,[service],cfg)) == 1

def ticket_hash(token):
    return hashlib.sha256(token.encode("ascii")).hexdigest()

def open_ticket(service,question,cfg):
    token=secrets.token_urlsafe(32)
    rows=db_query("SELECT inbound_interest.open_conversation($1,$2,$3) AS opened",
                  [ticket_hash(token),service,question],cfg)
    return token if len(rows)==1 and rows[0].get("opened") in (True,"t","true") else None

def read_ticket(token,cfg):
    rows=db_query("SELECT * FROM inbound_interest.read_conversation($1)",[ticket_hash(token)],cfg)
    return rows[0] if len(rows)==1 else None

def serve(environ,respond,cfg,*,store=record_interest,create_ticket=open_ticket,lookup_ticket=read_ticket):
    origin=cfg.get("INTEREST_PUBLIC_ORIGIN","")
    if not origin.startswith("https://") or not cfg.get("INTEREST_DATABASE_URL"):
        return respond("503 Service Unavailable","Talep sistemi hazır değil.")
    method,path=environ.get("REQUEST_METHOD"),environ.get("PATH_INFO")
    if method=="GET" and path=="/":
        options="".join(f'<option value="{k}">{v}</option>' for k,v in SERVICES.items())
        questions="".join(f'<option value="{k}">{v}</option>' for k,v in QUESTIONS.items())
        return respond("200 OK", """<!doctype html><html lang="tr"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Dijital hizmet talebi</title>
<style>body{font:16px system-ui;background:#edf3f8;color:#18324a;margin:0}main{max-width:680px;margin:6vh auto;padding:24px}article,form{background:white;padding:22px;border-radius:14px;margin:14px 0}select,button,input{font:inherit;width:100%;padding:12px;margin-top:12px;box-sizing:border-box}button{background:#18324a;color:white;border:0;border-radius:8px}small{display:block;color:#46596a}.trap{position:absolute;left:-9999px}</style>
<main><h1>İşletmeniz için dijital çözümler</h1>
<article><h2>Web sitesi</h2>Mobil uyumlu işletme tanıtımı.</article>
<article><h2>WhatsApp otomasyonu</h2>Müşteri iletişim iş akışları.</article>
<article><h2>İşletme otomasyonu</h2>Tekrarlanan işlerin dijitalleştirilmesi.</article>
<form method="post" action="/interest"><h2>Hizmete ilgi bildir</h2>
<label>Hizmet<select name="service">"""+options+"""</select></label>
<div class="trap" aria-hidden="true"><label>Boş bırakın<input name="website" tabindex="-1" autocomplete="off"></label></div>
<button>İlgi bildir</button></form>
<form method="post" action="/conversation"><h2>Hizmet hakkında yanıt iste</h2>
<label>Hizmet<select name="service">"""+options+"""</select></label>
<label>Talep türü<select name="question">"""+questions+"""</select></label>
<div class="trap" aria-hidden="true"><label>Boş bırakın<input name="website" tabindex="-1" autocomplete="off"></label></div>
<p>İsim, telefon ve e-posta alınmaz. Özel talep kodunuzla işletme yanıtını kontrol edebilirsiniz. Kodunuzu kimseyle paylaşmayın. Yanıt 30 gün görüntülenebilir. E-posta gönderilmez. Barındırma altyapısı bağlantı logları tutabilir.</p>
<button>Yanıt iste</button></form>
<form method="post" action="/conversation-status"><h2>Yanıtınızı kontrol edin</h2>
<label>Talep kodu<input name="token" required maxlength="43" autocomplete="off"></label>
<button>Yanıtı gör</button></form></main></html>""",True)
    if method!="POST" or path not in ("/interest","/conversation","/conversation-status"):
        return respond("404 Not Found","Bulunamadı.")
    if environ.get("HTTP_ORIGIN")!=origin:
        return respond("403 Forbidden","Geçersiz istek kaynağı.")
    if environ.get("CONTENT_TYPE","").split(";")[0]!="application/x-www-form-urlencoded":
        return respond("415 Unsupported Media Type","Geçersiz içerik.")
    try:
        n=int(environ.get("CONTENT_LENGTH","0"))
        if not 0<n<=256:
            raise ValueError()
        fields=parse_qs(environ["wsgi.input"].read(n).decode("utf-8"),keep_blank_values=True,max_num_fields=3,strict_parsing=True)
        if any(len(v)!=1 for v in fields.values()):
            raise ValueError()
        if path=="/conversation-status":
            if set(fields)!={"token"} or not TOKEN.fullmatch(fields["token"][0]):
                raise ValueError()
        else:
            expected={"service","website","question"} if path=="/conversation" else {"service","website"}
            if set(fields)!=expected or fields["service"][0] not in SERVICES or fields["website"][0]:
                raise ValueError()
            if path=="/conversation" and fields["question"][0] not in QUESTIONS:
                raise ValueError()
    except (ValueError,UnicodeError):
        return respond("400 Bad Request","Geçersiz talep.")
    try:
        if path=="/conversation":
            token=create_ticket(fields["service"][0],fields["question"][0],cfg)
            if not token:
                return respond("429 Too Many Requests","Günlük talep sınırı doldu.")
            return respond("201 Created","Talebiniz alındı. Kodu güvenli biçimde saklayın; yanıtınızı siteden kontrol edin: "+token)
        if path=="/conversation-status":
            row=lookup_ticket(fields["token"][0],cfg)
            if not row:
                return respond("404 Not Found","Talep bulunamadı veya süresi doldu.")
            return respond("200 OK",SERVICES[row["service"]]+" / "+QUESTIONS[row["question"]]+" — "+REPLIES[row["reply"]])
        if not store(fields["service"][0],cfg):
            return respond("429 Too Many Requests","Günlük talep sınırı doldu.")
    except Exception:
        return respond("503 Service Unavailable","Talep kaydedilemedi veya okunamadı.")
    return respond("201 Created","Hizmete yönelik talebiniz kaydedildi. İletişim bilgisi alınmadı.")
