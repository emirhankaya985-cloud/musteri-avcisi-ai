"""One-time owner-only notification after durable nationwide scan completion."""
from email.message import EmailMessage
import os
import smtplib
import ssl

from .gmail_selftest import sender_credentials, SERVER, PORT
from .review_private import connect_private_database

NOTICE_KEY = "national-81-provinces-completed-20261208"
APPROVAL = "OWNER_81_PROVINCES_NOTICE_ONCE"


def run(env=None, connection=None, smtp_factory=None, output=print):
    env = os.environ if env is None else env
    if env.get("OWNER_COVERAGE_NOTICE_APPROVED") != APPROVAL:
        raise RuntimeError("Owner notification not authorized")
    owns = connection is None
    conn = connection or connect_private_database(env.get("REVIEW_DATABASE_URL"))
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT province_code,status, "
                        "(SELECT count(*) FROM jsonb_object_keys(coalesce(province_state->'completed_items','{}'::jsonb))) "
                        "FROM public.owner_province_scan_coverage ORDER BY province_code")
            rows = cur.fetchall()
            completed = sum(status == "completed" for _, status, _ in rows)
            if (len(rows) != 81 or {str(code) for code, _, _ in rows} !=
                    {f"{n:02d}" for n in range(1,82)} or completed != 81):
                output(f"OWNER_COVERAGE_NOTICE: waiting; completed={completed}/81; smtp=0")
                return False
            districts = sum(int(count) for _, _, count in rows)
            cur.execute("SELECT count(*) FROM public.owner_leads")
            leads = int(cur.fetchone()[0])
            cur.execute("CREATE TABLE IF NOT EXISTS public.owner_coverage_notice_receipts ("
                        "notice_key text PRIMARY KEY, claimed_at timestamptz NOT NULL DEFAULT now(), "
                        "accepted_at timestamptz)")
            cur.execute("SELECT 1 FROM public.owner_coverage_notice_receipts WHERE notice_key=%s", (NOTICE_KEY,))
            if cur.fetchone():
                output("OWNER_COVERAGE_NOTICE: already claimed; smtp=0")
                return False
        address, password = sender_credentials(env)
        message = EmailMessage()
        message["From"] = address
        message["To"] = address
        message["Subject"] = "Müşteri Avcısı AI — 81 il taraması tamamlandı"
        message.set_content(
            f"Türkiye geneli tarama tamamlandı.\n\n"
            f"İl: 81/81\nDoğrulanmış ilçe tarama kaydı: {districts}\n"
            f"Toplam işletme kaydı: {leads}\n\n"
            "Kaynak: Müşteri Avcısı AI özel Neon veritabanı.\n"
            "https://github.com/emirhankaya985-cloud/musteri-avcisi-ai/actions\n"
        )
        factory = smtp_factory or smtplib.SMTP_SSL
        with factory(SERVER, PORT, context=ssl.create_default_context(), timeout=30) as smtp:
            smtp.login(address, password)
            # Reserve once after login, before delivery. Uncertain sends are
            # never automatically replayed.
            with conn.transaction():
                with conn.cursor() as cur:
                    cur.execute("INSERT INTO public.owner_coverage_notice_receipts(notice_key) "
                                "VALUES (%s) ON CONFLICT DO NOTHING RETURNING notice_key", (NOTICE_KEY,))
                    if cur.fetchone() is None:
                        output("OWNER_COVERAGE_NOTICE: already claimed; smtp=0")
                        return False
            if smtp.send_message(message, from_addr=address, to_addrs=[address]):
                raise RuntimeError("Owner notification rejected; claim retained")
            with conn.cursor() as cur:
                cur.execute("UPDATE public.owner_coverage_notice_receipts SET accepted_at=now() "
                            "WHERE notice_key=%s", (NOTICE_KEY,))
        output("OWNER_COVERAGE_NOTICE: SMTP accepted=1; owner only")
        return True
    finally:
        if owns:
            conn.close()


if __name__ == "__main__":
    try:
        run()
    except Exception:
        raise SystemExit("Owner coverage notification failed; private details redacted") from None
