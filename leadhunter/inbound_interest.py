"""Contact-free service interest form. Only daily aggregate counts are saved."""
import json
import os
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


def record_interest(service, cfg):
    dsn = cfg["INTEREST_DATABASE_URL"]
    host = urlsplit(dsn).hostname
    if not host or not host.endswith(".neon.tech"):
        raise ValueError("Invalid database host")
    request = Request("https://"+host+"/sql", data=json.dumps(
        {"query":QUERY,"params":[service]}).encode(), headers={
        "Content-Type":"application/json", "Neon-Connection-String":dsn,
        "Neon-Raw-Text-Output":"true"}, method="POST")
    with build_opener(NoRedirect()).open(request, timeout=12) as response:
        result=json.load(response)
    return len(result["rows"]) == 1


def serve(environ, respond, cfg, *, store=record_interest):
    origin=cfg.get("INTEREST_PUBLIC_ORIGIN","")
    if not origin.startswith("https://") or not cfg.get("INTEREST_DATABASE_URL"):
        return respond("503 Service Unavailable","Talep sistemi hazır değil.")
    method,path=environ.get("REQUEST_METHOD"),environ.get("PATH_INFO")
    if method=="GET" and path=="/":
        options="".join(f'<option value="{k}">{v}</option>' for k,v in SERVICES.items())
        return respond("200 OK", """<!doctype html><html lang="tr"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Dijital hizmet talebi</title>
<style>body{font:16px system-ui;background:#edf3f8;color:#18324a;margin:0}main{max-width:680px;margin:6vh auto;padding:24px}article,form{background:white;padding:22px;border-radius:14px;margin:14px 0}select,button{font:inherit;width:100%;padding:12px;margin-top:12px}button{background:#18324a;color:white;border:0;border-radius:8px}small{display:block;color:#46596a}.trap{position:absolute;left:-9999px}</style>
<main><h1>İşletmeniz için dijital çözümler</h1>
<article><h2>Web sitesi</h2>Mobil uyumlu işletme tanıtımı.</article>
<article><h2>WhatsApp otomasyonu</h2>Müşteri iletişim iş akışları.</article>
<article><h2>İşletme otomasyonu</h2>Tekrarlanan işlerin dijitalleştirilmesi.</article>
<form method="post" action="/interest"><h2>Hizmet talebi bırakın</h2>
<label for="service">İlgilendiğiniz hizmet</label><select name="service" id="service">"""+options+"""</select>
<div class="trap" aria-hidden="true"><label>Boş bırakın<input name="website" tabindex="-1" autocomplete="off"></label></div>
<p>İsim, e-posta ve telefon alınmaz. Yalnızca günlük hizmet talebi sayacı kaydedilir.
Size bireysel yanıt veya teklif gönderilmez. Barındırma altyapısı bağlantı logları tutabilir.</p>
<button>Talebi kaydet</button></form></main></html>""",True)
    if method!="POST" or path!="/interest":
        return respond("404 Not Found","Bulunamadı.")
    if environ.get("HTTP_ORIGIN")!=origin:
        return respond("403 Forbidden","Geçersiz istek kaynağı.")
    if environ.get("CONTENT_TYPE","").split(";")[0]!="application/x-www-form-urlencoded":
        return respond("415 Unsupported Media Type","Geçersiz içerik.")
    try:
        n=int(environ.get("CONTENT_LENGTH","0"))
        if not 0<n<=256:
            raise ValueError()
        fields=parse_qs(environ["wsgi.input"].read(n).decode("utf-8"),keep_blank_values=True,max_num_fields=2,strict_parsing=True)
        if set(fields)!={"service","website"} or any(len(v)!=1 for v in fields.values()):
            raise ValueError()
        service=fields["service"][0]
        if service not in SERVICES or fields["website"][0]:
            raise ValueError()
    except (ValueError,UnicodeError):
        return respond("400 Bad Request","Geçersiz talep.")
    try:
        if not store(service,cfg):
            return respond("429 Too Many Requests","Günlük talep sınırı doldu.")
    except Exception:
        return respond("503 Service Unavailable","Talep kaydedilemedi.")
    return respond("201 Created","Hizmete yönelik talebiniz kaydedildi. İletişim bilgisi alınmadı.")
