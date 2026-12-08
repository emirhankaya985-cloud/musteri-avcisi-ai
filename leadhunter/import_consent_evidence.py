"""Import independently verified, owner/provider-attested consent records.

Private input only; this module does not discover consent, send mail, or
override opt-outs. A public business address is never permission evidence.
"""
from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timedelta, timezone

from .import_iys_evidence import EVIDENCE_ID, MAX_BYTES
from .mail_tracking import normalized_email
from .outreach import valid_recipient
from .review_private import connect_private_database


def _timestamp(value):
    if not isinstance(value, str):
        raise ValueError("Missing evidence timestamp")
    stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if stamp.tzinfo is None:
        raise ValueError("Evidence timestamp must be timezone-aware")
    return stamp.astimezone(timezone.utc)


def parse_document(raw, now=None):
    if isinstance(raw, bytes):
        if len(raw) > MAX_BYTES:
            raise ValueError("Evidence file exceeds size limit")
        raw = raw.decode("utf-8-sig")
    if not isinstance(raw, str) or len(raw.encode("utf-8")) > MAX_BYTES:
        raise ValueError("Invalid evidence file")
    doc = json.loads(raw)
    if not isinstance(doc, dict) or doc.get("schema") != "consent-business-evidence-v1":
        raise ValueError("Unsupported consent evidence schema")
    rows = doc.get("records")
    if not isinstance(rows, list) or not 1 <= len(rows) <= 5000:
        raise ValueError("Expected 1 to 5000 evidence records")
    now = now or datetime.now(timezone.utc)
    seen, records = set(), []
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("Invalid consent evidence row")
        address = normalized_email(row.get("email"))
        reference = row.get("evidence_ref")
        if (not valid_recipient(address) or address in seen
                or not isinstance(reference, str) or not EVIDENCE_ID.fullmatch(reference)
                or type(row.get("consent_active")) is not bool
                or type(row.get("opted_out")) is not bool
                or row.get("permission_verified") is not True):
            raise ValueError("Exact recipient and independently verified evidence required")
        granted = _timestamp(row.get("consent_granted_at"))
        verified = _timestamp(row.get("verified_at"))
        if not granted <= verified <= now:
            raise ValueError("Invalid consent chronology")
        if now - verified > timedelta(days=30):
            raise ValueError("Consent evidence verification is stale")
        seen.add(address)
        records.append(dict(recipient=address, route="consent",
                            evidence_ref=reference,
                            consent_granted_at=granted.isoformat(),
                            verified_at=verified.isoformat(),
                            consent_active=row["consent_active"],
                            opted_out=row["opted_out"],
                            hold=not row["consent_active"] or row["opted_out"]))
    return records


def import_records(conn, records):
    counts = dict(input=len(records), matched=0, updated=0, held=0)
    with conn.transaction():
        with conn.cursor() as cur:
            cur.execute("SELECT pg_advisory_xact_lock(789654324)")
            for record in records:
                cur.execute(
                    "SELECT osm_id,lead_data FROM owner_leads WHERE "
                    "lower(btrim(coalesce(lead_data#>>'{_auto_mail,recipient}', "
                    "lead_data#>>'{_mail,recipient}',lead_data->>'email','')))=%s FOR UPDATE",
                    (record["recipient"],))
                rows = cur.fetchall()
                if not rows:
                    continue
                counts["matched"] += 1
                if len(rows) != 1:
                    counts["held"] += 1
                    if not record["hold"]:
                        continue
                for lead_id, data in rows:
                    data = json.loads(data) if isinstance(data, str) else data
                    old = data.get("marketing_eligibility") or {}
                    if not isinstance(old, dict):
                        counts["held"] += 1
                        continue
                    if (old.get("opted_out") is True or old.get("iys_rejected") is True
                            or old.get("hold") is True) and not record["hold"]:
                        counts["held"] += 1
                        continue
                    if old.get("recipient") and normalized_email(old["recipient"]) != record["recipient"]:
                        counts["held"] += 1
                        continue
                    if record["hold"]:
                        # A real withdrawal always wins; preserve existing refusal.
                        merged = {**old, **record,
                                  "opted_out": old.get("opted_out") is True or record["opted_out"]}
                    else:
                        try:
                            if old.get("verified_at") and _timestamp(old["verified_at"]) > _timestamp(record["verified_at"]):
                                counts["held"] += 1
                                continue
                        except (TypeError, ValueError, OverflowError):
                            counts["held"] += 1
                            continue
                        merged = record
                    if old == merged:
                        continue
                    cur.execute("UPDATE owner_leads SET lead_data=jsonb_set(lead_data,"
                                "'{marketing_eligibility}',%s::jsonb,true),updated_at=now() "
                                "WHERE osm_id=%s", (json.dumps(merged), lead_id))
                    counts["updated"] += 1
    return counts


def run(path, env=None, connection=None, output=print):
    env = os.environ if env is None else env
    with open(path, "rb") as f:
        records = parse_document(f.read(MAX_BYTES + 1))
    owns = connection is None
    conn = connection or connect_private_database(env.get("REVIEW_DATABASE_URL"))
    try:
        result = import_records(conn, records)
    finally:
        if owns:
            conn.close()
    output("CONSENT_IMPORT: " + "; ".join(f"{k}={v}" for k, v in result.items())
           + "; recipients_logged=0; smtp_attempts=0")
    return result


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("usage: python -m leadhunter.import_consent_evidence PRIVATE_JSON_PATH")
    try:
        run(sys.argv[1])
    except Exception:
        raise SystemExit("Consent import failed; private details redacted") from None
