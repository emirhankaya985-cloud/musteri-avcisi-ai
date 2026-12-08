"""One owner-only notification after verified complete national coverage."""
import os
import smtplib
import ssl
from email.message import EmailMessage
from .gmail_selftest import sender_credentials
from .review_private import connect_private_database

SUBJECT = "Müşteri Avcısı AI — 81 il taraması tamamlandı"
KEY = "national-81-completed-20261208"

def run():
    conn = connect_private_database(os.environ["REVIEW_DATABASE_URL"])
    try:
        with conn.cursor() as cur:
            cur.execute("""SELECT province_code,status,
                (SELECT count(*) FROM jsonb_object_keys(
                    coalesce(province_state->'completed_items','{}'::jsonb)))
                FROM owner_province_scan_coverage ORDER BY province_code""")
            rows = cur.fetchall()
            expected = {f"{n:02d}" for n in range(1,82)}
            count = sum(row[2] for row in rows)
            complete = (len(rows) == 81
                        and {str(row[0]).zfill(2) for row in rows} == expected
                        and all(row[1] == "completed" for row in rows)
                        and count == 973)
            if not complete:
                print("NATIONAL_OWNER_NOTICE: incomplete; mail_sent=0")
                return
            cur.execute("SELECT count(*) FROM owner_leads")
            leads = cur.fetchone()[0]
            cur.execute("""CREATE TABLE IF NOT EXISTS owner_national_completion_notices (
                notice_key text PRIMARY KEY,
                claimed_at timestamptz NOT NULL DEFAULT now(),
                accepted_at timestamptz
            )""")
            cur.execute("SELECT accepted_at FROM owner_national_completion_notices WHERE notice_key=%s",(KEY,))
            prior = cur.fetchone()
        conn.commit()
        if prior is not None:
            if prior[0] is None:
                raise RuntimeError("Prior SMTP claim uncertain; refusing duplicate")
            print("NATIONAL_OWNER_NOTICE: already accepted; mail_sent=0")
            return
        address, password = sender_credentials(os.environ)
        message = EmailMessage()
        message["From"] = address
        message["To"] = address
        message["Subject"] = SUBJECT
        message.set_content(f"Türkiye geneli tarama tamamlandı.\n\nTamamlanan il: 81/81\nTamamlanan ilçe: {count}/973\nToplam işletme kaydı: {leads}\n")
        with smtplib.SMTP_SSL("smtp.gmail.com",465,context=ssl.create_default_context(),timeout=30) as smtp:
            smtp.login(address,password)
            with conn.cursor() as cur:
                cur.execute("""INSERT INTO owner_national_completion_notices(notice_key)
                    VALUES(%s) ON CONFLICT DO NOTHING RETURNING notice_key""",(KEY,))
                claimed = cur.fetchone()
            conn.commit()
            if not claimed:
                print("NATIONAL_OWNER_NOTICE: duplicate claim prevented; mail_sent=0")
                return
            if smtp.send_message(message,from_addr=address,to_addrs=[address]):
                raise RuntimeError("SMTP refused notification")
            with conn.cursor() as cur:
                cur.execute("UPDATE owner_national_completion_notices SET accepted_at=now() WHERE notice_key=%s",(KEY,))
            conn.commit()
        print("NATIONAL_OWNER_NOTICE: SMTP accepted=1; inbox delivery not independently verified")
    finally:
        conn.close()

if __name__ == "__main__":
    try:
        run()
    except Exception as exc:
        print("NATIONAL_OWNER_NOTICE_FAILURE: " + type(exc).__name__)
        raise SystemExit(1) from None
