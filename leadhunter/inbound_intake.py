"""Isolated inbound request form. No SMTP, advertising consent or CRM writes."""
import os
import re
import uuid
from html import escape
from urllib.parse import parse_qs, urlsplit

SERVICES = {"website": "Web sitesi", "automation": "İşletme otomasyonu",
            "whatsapp": "WhatsApp otomasyonu"}
EMAIL = re.compile(r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,63}")
MAX_BODY = 4096


def save_request(email, service):
    import psycopg
    with psycopg.connect(os.environ["INBOUND_DATABASE_URL"],
                         sslmode="require", connect_timeout=10) as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT pg_advisory_xact_lock(79261025)")
            cur.execute("SELECT count(*) FROM inbound.requests WHERE created_at >= now() - interval '24 hours'")
            if cur.fetchone()[0] >= 100:
                return False
            cur.execute("SELECT count(*) FROM inbound.requests WHERE email=%s AND created_at >= now() - interval '24 hours'", (email,))
            if cur.fetchone()[0] >= 3:
                return False
            cur.execute("INSERT INTO inbound.requests (request_id,email,service,notice_version) VALUES (%s,%s,%s,%s)",
                        (uuid.uuid4(), email, service, os.environ["INBOUND_NOTICE_VERSION"]))
    return True


def page(notice):
    options = "".join(f'<option value="{k}">{escape(v)}</option>' for k, v in SERVICES.items())
    return f"""<!doctype html><html lang="tr"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>İşletmeniz için dijital çözümler</title>
<style>body{{font:16px system-ui;color:#173047;background:#eef3f8;margin:0}}main{{max-width:650px;margin:5vh auto;padding:28px;background:white;border-radius:18px}}h1{{font-size:clamp(28px,5vw,42px);line-height:1.15}}label{{display:block;margin:18px 0 8px}}input,select,button{{font:inherit;padding:12px;max-width:100%;box-sizing:border-box}}input[type=email],select,button{{width:100%}}button{{margin-top:20px;background:#173047;color:white;border:0;border-radius:8px}}small{{display:block;white-space:pre-wrap}}.trap{{position:absolute;left:-9999px}}</style>
<main><h1>İşletmeniz için dijital çözümler</h1><p>Web sitesi veya otomasyon hakkında bilgi alın. Yalnızca talebinizle ilgili dönüş için e-posta adresinizi bırakın.</p>
<form method="post" action="/request">
<label for="email">E-posta adresiniz</label><input id="email" name="email" type="email" required maxlength="254" autocomplete="email">
<label for="service">İlgilendiğiniz hizmet</label><select id="service" name="service" required>{options}</select>
<div class="trap" aria-hidden="true"><label>Boş bırakın<input name="website" tabindex="-1" autocomplete="off"></label></div>
<h2>Aydınlatma</h2><small>{escape(notice)}</small>
<label><input type="checkbox" name="request_ack" value="yes" required> Aydınlatma metnini okudum ve seçtiğim hizmet hakkında dönüş talep ediyorum.</label>
<p>Bu talep genel reklam veya pazarlama izni değildir.</p><button>Bilgi talebi gönder</button></form></main></html>"""


def application(environ, start_response, *, store=save_request, config=None):
    cfg = os.environ if config is None else config
    def respond(status, body, html=False):
        data = body.encode("utf-8")
        start_response(status, [
            ("Content-Type", ("text/html" if html else "text/plain") + "; charset=utf-8"),
            ("Content-Length", str(len(data))),
            ("Cache-Control", "no-store"),
            ("X-Content-Type-Options", "nosniff"),
            ("Referrer-Policy", "no-referrer"),
            ("Content-Security-Policy", "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; frame-ancestors 'none'"),
        ])
        return [data]
    if environ.get("REQUEST_METHOD") == "GET" and environ.get("PATH_INFO") == "/healthz":
        return respond("200 OK", "ok")
    if cfg.get("INTEREST_ENABLED") == "true" and cfg.get("INBOUND_ENABLED") != "true":
        from .inbound_interest import serve
        return serve(environ, respond, cfg)
    if (cfg.get("INBOUND_ENABLED") != "true" and
            cfg.get("INBOUND_PREVIEW") == "true" and
            environ.get("REQUEST_METHOD") == "GET" and environ.get("PATH_INFO") == "/"):
        preview = """<!doctype html><html lang="tr"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Müşteri Avcısı AI | Dijital çözümler</title>
<style>body{font:16px system-ui;background:#f1f5f9;color:#18324a;margin:0}main{max-width:720px;margin:8vh auto;padding:28px}article{background:white;padding:20px;border-radius:12px;margin:12px 0}h1{font-size:clamp(28px,5vw,48px)}small{color:#52677a}</style>
<main><small>ÖNİZLEME — Veri toplama kapalı</small><h1>İşletmeniz için dijital çözümler</h1>
<p>İş süreçlerinizi sadeleştirin ve dijital varlığınızı geliştirin.</p>
<article><h2>Web sitesi</h2><p>İşletmenizi ve hizmetlerinizi tanıtan mobil uyumlu sayfalar.</p></article>
<article><h2>WhatsApp otomasyonu</h2><p>Sık sorulan sorular ve müşteri talepleri için iş akışları.</p></article>
<article><h2>İşletme otomasyonu</h2><p>Tekrarlanan işlemleri azaltmaya yönelik dijital araçlar.</p></article>
<p>Talep formu henüz açık değildir. Bu sayfa kişisel bilgi istemez.</p></main></html>"""
        return respond("200 OK", preview, True)
    origin = cfg.get("INBOUND_PUBLIC_ORIGIN", "").rstrip("/")
    notice = cfg.get("INBOUND_PRIVACY_NOTICE", "").strip()
    version = cfg.get("INBOUND_NOTICE_VERSION", "").strip()
    parsed = urlsplit(origin)
    if (cfg.get("INBOUND_ENABLED") != "true" or not notice or not version
            or not cfg.get("INBOUND_DATABASE_URL") or parsed.scheme != "https"
            or not parsed.netloc or parsed.path or parsed.query or parsed.fragment):
        return respond("503 Service Unavailable", "Talep formu henüz açılmadı.")
    method, path = environ.get("REQUEST_METHOD"), environ.get("PATH_INFO")
    if method == "GET" and path == "/":
        return respond("200 OK", page(notice), True)
    if method != "POST" or path != "/request":
        return respond("404 Not Found", "Bulunamadı.")
    if environ.get("HTTP_ORIGIN") != origin:
        return respond("403 Forbidden", "Geçersiz istek kaynağı.")
    if environ.get("CONTENT_TYPE", "").split(";")[0] != "application/x-www-form-urlencoded":
        return respond("415 Unsupported Media Type", "Geçersiz içerik türü.")
    try:
        size = int(environ.get("CONTENT_LENGTH", "0"))
        if not 0 < size <= MAX_BODY:
            raise ValueError()
        fields = parse_qs(environ["wsgi.input"].read(size).decode("utf-8"),
                          keep_blank_values=True, max_num_fields=4, strict_parsing=True)
        if set(fields) != {"email", "service", "website", "request_ack"} or any(len(v) != 1 for v in fields.values()):
            raise ValueError()
        email = fields["email"][0].strip().lower()
        service = fields["service"][0]
        if (len(email) > 254 or not EMAIL.fullmatch(email) or service not in SERVICES
                or fields["website"][0] or fields["request_ack"][0] != "yes"):
            raise ValueError()
    except (ValueError, UnicodeError):
        return respond("400 Bad Request", "Lütfen geçerli bilgileri girin.")
    try:
        if not store(email, service):
            return respond("429 Too Many Requests", "Talep sınırı aşıldı. Daha sonra deneyin.")
    except Exception:
        return respond("503 Service Unavailable", "Talep kaydedilemedi. Daha sonra deneyin.")
    return respond("201 Created", "Talebiniz kaydedildi. Bu kayıt reklam izni değildir.")
