"""Bounded private research for existing CRM leads with no email address.

This worker reads public business websites and persists source-backed findings
to the private CRM. It never guesses addresses, verifies mailboxes, sends mail,
or changes any marketing permission or outbound-mail state.
"""
from __future__ import annotations

import json
import os
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit

from .contact_email import discover_email
from .outreach import valid_recipient
from .review_private import connect_private_database

DEFAULT_BATCH_SIZE = 25
MAX_BATCH_SIZE = 50
HOST_COOLDOWN = timedelta(days=30)
RESEARCHER_VERSION = "2026-12-05-v3"

# Read only the fields needed to select bounded research candidates. In particular,
# never ship the entire CRM JSON (which also contains mail/history evidence) per run.
LEAD_RESEARCH_SQL = """
SELECT osm_id,
 jsonb_build_object(
  'website',CASE WHEN length(lead_data->>'website')<=512 THEN lead_data->>'website' END,
  '_has_email',length(btrim(coalesce(lead_data->>'email',''))) > 0,
  'email_check',CASE WHEN length(lead_data->>'email_check')<=32 THEN lead_data->>'email_check' END,
  '_auto_mail',jsonb_build_object(
    'email_check',CASE WHEN length(lead_data#>>'{_auto_mail,email_check}')<=32 THEN lead_data#>>'{_auto_mail,email_check}' END,
    'state',CASE WHEN length(lead_data#>>'{_auto_mail,state}')<=32 THEN lead_data#>>'{_auto_mail,state}' END),
  '_mail',jsonb_build_object(
    'state',CASE WHEN length(lead_data#>>'{_mail,state}')<=32 THEN lead_data#>>'{_mail,state}' END),
  'marketing_eligibility',jsonb_build_object(
    'opted_out',CASE WHEN lead_data#>>'{marketing_eligibility,opted_out}' IN ('true','false')
                     THEN lead_data#>>'{marketing_eligibility,opted_out}'='true' END),
  'email_research',jsonb_build_object(
    'status',CASE WHEN length(lead_data#>>'{email_research,status}')<=40 THEN lead_data#>>'{email_research,status}' END,
    'researcher_version',CASE WHEN length(lead_data#>>'{email_research,researcher_version}')<=64 THEN lead_data#>>'{email_research,researcher_version}' END,
    'checked_at',CASE WHEN length(lead_data#>>'{email_research,checked_at}')<=64 THEN lead_data#>>'{email_research,checked_at}' END),
  'email_research_attempt',jsonb_build_object(
    'status',CASE WHEN length(lead_data#>>'{email_research_attempt,status}')<=40 THEN lead_data#>>'{email_research_attempt,status}' END,
    'researcher_version',CASE WHEN length(lead_data#>>'{email_research_attempt,researcher_version}')<=64 THEN lead_data#>>'{email_research_attempt,researcher_version}' END,
    'checked_at',CASE WHEN length(lead_data#>>'{email_research_attempt,checked_at}')<=64 THEN lead_data#>>'{email_research_attempt,checked_at}' END)
 ) AS lead_data,status
FROM owner_leads
WHERE status='review' AND nullif(btrim(lead_data->>'website'),'') IS NOT NULL
  AND length(lead_data->>'website')<=512
ORDER BY updated_at,osm_id
"""

DRAFT_ROWS_SQL = """
SELECT osm_id,
 jsonb_build_object(
  'website',CASE WHEN length(lead_data->>'website')<=512 THEN lead_data->>'website' END,
  'email',CASE WHEN length(lead_data->>'email')<=320 THEN lead_data->>'email' END,
  'email_source',CASE WHEN length(lead_data->>'email_source')<=512 THEN lead_data->>'email_source' END,
  'email_research',jsonb_build_object(
    'status',CASE WHEN length(lead_data#>>'{email_research,status}')<=40 THEN lead_data#>>'{email_research,status}' END),
  'marketing_eligibility',jsonb_build_object(
    'opted_out',CASE WHEN lead_data#>>'{marketing_eligibility,opted_out}' IN ('true','false')
                     THEN lead_data#>>'{marketing_eligibility,opted_out}'='true' END),
  '_auto_mail',jsonb_build_object(
    'state',CASE WHEN length(lead_data#>>'{_auto_mail,state}')<=32 THEN lead_data#>>'{_auto_mail,state}' END,
    'email_check',CASE WHEN length(lead_data#>>'{_auto_mail,email_check}')<=32 THEN lead_data#>>'{_auto_mail,email_check}' END),
  '_mail',jsonb_build_object(
    'state',CASE WHEN length(lead_data#>>'{_mail,state}')<=32 THEN lead_data#>>'{_mail,state}' END)
 ) AS lead_data,status
FROM owner_leads
WHERE status='review'
  AND lead_data->'email_research'->>'status'='public_address_found'
  AND coalesce(lead_data->'_auto_mail'->>'state','') IN ('','skipped')
  AND coalesce(lead_data->'_auto_mail'->>'email_check','') <> 'no_mx'
  AND coalesce(lead_data->'_mail'->>'state','') NOT IN ('sending','accepted','uncertain')
ORDER BY updated_at,osm_id LIMIT %s
"""

def _host(website):
    try:
        value = str(website or "").strip()
        if value and "://" not in value:
            value = "https://" + value
        host = (urlsplit(value).hostname or "").casefold().removeprefix("www.")
        return host or None
    except ValueError:
        return None


def _public_site_host(url):
    try:
        value = str(url or "").strip()
        if value and "://" not in value:
            value = "https://" + value
        parsed = urlsplit(value)
        if (parsed.scheme not in ("http", "https") or parsed.username or parsed.password
                or parsed.port not in (None, 80, 443)):
            return None
        return _host(value)
    except (TypeError, ValueError):
        return None


def _source_matches_website(website, source):
    website_host = _public_site_host(website)
    source_host = _public_site_host(source)
    return bool(website_host and source_host and website_host == source_host)


def _retrieved_at(found, fallback):
    try:
        value = datetime.fromisoformat(
            str(found.get("email_retrieved_at") or "").replace("Z", "+00:00"))
        if value.tzinfo is None or value.utcoffset() is None:
            return fallback
        return value.astimezone(timezone.utc).isoformat()
    except (TypeError, ValueError, OverflowError):
        return fallback


def _json_object(value):
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except (TypeError, ValueError):
            return {}
    return value if isinstance(value, dict) else {}


def _recent_attempt(data, now):
    item = data.get("email_research_attempt") or data.get("email_research")
    if not isinstance(item, dict):
        return False
    if item.get("researcher_version") != RESEARCHER_VERSION:
        return False
    stamp = item.get("checked_at")
    if not isinstance(stamp, str):
        return False
    try:
        checked = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
    except ValueError:
        return False
    if checked.tzinfo is None:
        return False
    return now - checked < HOST_COOLDOWN


def _eligible(row):
    lead_id, raw, status = row
    data = _json_object(raw)
    if status != "review" or not data.get("website"):
        return None
    email = str(data.get("email") or "").strip()
    checks = {data.get("email_check"),
              (data.get("_auto_mail") or {}).get("email_check")}
    force_research = bool(email and "no_mx" in checks)
    if email and not force_research:
        return None
    eligibility = data.get("marketing_eligibility")
    if isinstance(eligibility, dict) and eligibility.get("opted_out") is True:
        return None
    mail = data.get("_auto_mail") or {}
    manual = data.get("_mail") or {}
    if mail.get("state") in ("sending", "accepted", "uncertain"):
        return None
    if manual.get("state") in ("sending", "accepted", "uncertain"):
        return None
    host = _host(data.get("website"))
    if not host:
        return None
    return {"id": lead_id, **data, "_research_host": host,
            "_force_email_research": force_research}


def _persist(connection, lead, found, checked_at):
    attempt = {"checked_at": checked_at, "researcher_version": RESEARCHER_VERSION}
    if found:
        email = str(found.get("email") or "").strip().casefold()
        source = str(found.get("email_source") or "").strip()
        if not valid_recipient(email) or not _source_matches_website(lead.get("website"), source):
            return False
        source_host = _public_site_host(source)
        email_domain = email.rsplit("@", 1)[1].casefold()
        retrieved_at = _retrieved_at(found, checked_at)
        evidence = {
            "status": "public_address_found",
            "source_url": source,
            "source_host": source_host,
            "source_type": "business_website_public_contact",
            "retrieved_at": retrieved_at,
            "email_domain": email_domain,
            "checked_at": checked_at,
            # Website discovery is not mailbox/MX verification. Clear any old
            # top-level check so CRM export falls back to the fresh mail check.
            "email_check": "unchecked",
            "researcher_version": RESEARCHER_VERSION,
        }
        update = {"email": email, "email_source": source,
                  "email_source_host": source_host,
                  "email_source_type": "business_website_public_contact",
                  "email_retrieved_at": retrieved_at,
                  "email_domain": email_domain,
                  "email_check": None, "email_research": evidence,
                  "email_research_attempt": {**attempt, "status": "public_address_found"}}
    else:
        attempt["status"] = "no_new_public_address" if lead.get("_force_email_research") else "no_unique_public_address"
        attempt["email_check"] = "not_found"
        if lead.get("_force_email_research"):
            update = {"email_research_attempt": attempt}
        else:
            update = {"email_research": {**attempt,
                                          "status": "no_unique_public_address"},
                      "email_research_attempt": attempt}
        email = None
    website = lead.get("website")
    with connection.cursor() as cur:
        cur.execute(
            "UPDATE owner_leads SET lead_data=lead_data || %s::jsonb,updated_at=now() "
            "WHERE osm_id=%s AND status='review' "
            "AND coalesce(lead_data->>'website','')=%s "
            "AND (coalesce(btrim(lead_data->>'email'),'')='' OR "
            "lead_data->>'email_check'='no_mx' OR "
            "lead_data#>>'{_auto_mail,email_check}'='no_mx') "
            "AND coalesce(lead_data->'_auto_mail'->>'state','') NOT IN "
            "('sending','accepted','uncertain') "
            "AND coalesce(lead_data->'_mail'->>'state','') NOT IN "
            "('sending','accepted','uncertain') "
            "AND coalesce(lead_data->'marketing_eligibility'->>'opted_out','false') <> 'true'",
            (json.dumps(update, ensure_ascii=False), lead["id"], website),
        )
        return cur.rowcount == 1


def _public_email_draft_lead(row):
    """Return an unsent-draft candidate only with same-site public evidence."""
    lead_id, raw, status = row
    data = _json_object(raw)
    research = data.get("email_research")
    email = str(data.get("email") or "").strip().casefold()
    source = str(data.get("email_source") or "").strip()
    if status != "review" or not isinstance(research, dict):
        return None
    if research.get("status") != "public_address_found":
        return None
    if not valid_recipient(email) or not _source_matches_website(data.get("website"), source):
        return None
    eligibility = data.get("marketing_eligibility")
    if isinstance(eligibility, dict) and eligibility.get("opted_out") is True:
        return None
    for key in ("_auto_mail", "_mail"):
        state = (data.get(key) or {}).get("state")
        if state in ("sending", "accepted", "uncertain"):
            return None
    return {"id": lead_id, **data}


def run(connection=None, *, env=None, discover=discover_email, now=None,
        batch_size=DEFAULT_BATCH_SIZE, output=print, budget=None):
    """Research a small batch and return aggregate-only result counts.

    Recent attempts on the same website host suppress repeat fetches for 30
    days, so branch-heavy CRM records cannot hammer the same website. A
    discovered address is only a public-source finding, not mailbox validation
    or legal permission to contact.
    """
    if type(batch_size) is not int or not 1 <= batch_size <= MAX_BATCH_SIZE:
        raise ValueError(f"batch_size must be between 1 and {MAX_BATCH_SIZE}")
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        raise ValueError("Research clock must be timezone-aware")
    stamp = now.astimezone(timezone.utc).isoformat()
    own = connection is None
    db = connection if connection is not None else connect_private_database(
        (os.environ if env is None else env).get("REVIEW_DATABASE_URL"))
    counts = {"considered": 0, "researched": 0, "addresses_found": 0,
              "not_found": 0, "drafts_prepared": 0,
              "drafts_mx_blocked": 0, "drafts_other_blocked": 0,
              "host_cooldown": 0, "write_conflicts": 0}
    try:
        with db.cursor() as cur:
            cur.execute("SELECT pg_try_advisory_lock(985402619)")
            acquired = bool(cur.fetchone()[0])
        if not acquired:
            output("CONTACT_RESEARCH: skipped=another_worker; addresses=0")
            return {**counts, "skipped": True}
        try:
            with db.cursor() as cur:
                cur.execute(LEAD_RESEARCH_SQL)
                rows = cur.fetchall()
            leads = [item for row in rows if (item := _eligible(row)) is not None]
            recent_hosts = {
                _host(_json_object(raw).get("website"))
                for _, raw, _ in rows
                if _host(_json_object(raw).get("website"))
                and _recent_attempt(_json_object(raw), now)
            }
            selected = []
            used_hosts = set()
            if budget is not None:
                budget.load(db)
                batch_size = min(batch_size, budget.remaining)
                if batch_size == 0:
                    output('CONTACT_RESEARCH: daily limit already reached; smtp_attempts=0')
                    return {**counts, 'skipped': True}
            for lead in leads:
                counts["considered"] += 1
                host = lead["_research_host"]
                if (host in recent_hosts or host in used_hosts
                        or (budget is not None and budget.previously_claimed(host))):
                    counts["host_cooldown"] += 1
                    continue
                selected.append(lead)
                used_hosts.add(host)
                if len(selected) >= batch_size:
                    break
            for lead in selected:
                # Existing crawler enforces same-host URLs, public IPs, three
                # pages, short timeouts, and unique-address-only results.
                if budget is not None:
                    if not budget.can_start():
                        output('CONTACT_RESEARCH: budget reached; remaining records stay pending')
                        break
                    if not budget.claim(db, lead['_research_host']):
                        continue
                    from .research_limits import SiteDeadline
                    try:
                        result = budget.examine(discover, lead)
                    except SiteDeadline:
                        output('CONTACT_RESEARCH: site deadline; pending for a later day')
                        continue
                else:
                    result = discover(lead)
                result = result if isinstance(result, dict) else lead
                found = (result.get("email") and result.get("email_source")
                         and valid_recipient(str(result.get("email")).strip().casefold()))
                saved = _persist(db, lead, result if found else None, stamp)
                if not saved:
                    counts["write_conflicts"] += 1
                    continue
                counts["researched"] += 1
                if found:
                    counts["addresses_found"] += 1
                    if budget is not None and not budget.can_start():
                        continue  # Source finding is already saved; draft can resume later.
                    # Prepare a deterministic, unsent owner-review draft. This
                    # never changes marketing eligibility or calls SMTP.
                    from .automatic_mail import AutoMailStore
                    from .review_private import ReviewStore
                    draft_lead = {key: value for key, value in result.items()
                                  if key != "_force_email_research"}
                    draft = AutoMailStore(ReviewStore(db)).prepare(
                        draft_lead, {"MAIL_DRAFT_MODE": "template"}, opener=None)
                    if isinstance(draft, dict) and draft.get("state") == "draft":
                        counts["drafts_prepared"] += 1
                    elif isinstance(draft, dict) and draft.get("state") == "skipped":
                        if draft.get("email_check") in ("no_mx", "unchecked"):
                            counts["drafts_mx_blocked"] += 1
                        else:
                            counts["drafts_other_blocked"] += 1
                    else:
                        counts["drafts_other_blocked"] += 1
                else:
                    counts["not_found"] += 1
            # Retry only prior source-backed research that is still in review
            # and has no uncertain/sending/accepted attempt. This is draft
            # preparation only; no website fetch or SMTP call is made here.
            with db.cursor() as cur:
                cur.execute(
                    "SELECT count(*) FROM owner_leads WHERE status='review' "
                    "AND lead_data->'email_research'->>'status'='public_address_found' "
                    "AND lead_data->'_auto_mail'->>'state'='skipped' "
                    "AND lead_data->'_auto_mail'->>'email_check'='no_mx'")
                counts["drafts_mx_blocked"] += int(cur.fetchone()[0] or 0)
                cur.execute(DRAFT_ROWS_SQL, (batch_size,))
                draft_rows = cur.fetchall()
            from .automatic_mail import AutoMailStore
            from .review_private import ReviewStore
            mail_store = AutoMailStore(ReviewStore(db))
            for row in draft_rows:
                if budget is not None and not budget.can_start():
                    break
                lead = _public_email_draft_lead(row)
                if not lead:
                    continue
                # Avoid retrying immediately in the same research pass.
                if lead["id"] in {x["id"] for x in selected}:
                    continue
                draft = mail_store.prepare(lead, {"MAIL_DRAFT_MODE": "template"}, opener=None)
                if isinstance(draft, dict) and draft.get("state") == "draft":
                    counts["drafts_prepared"] += 1
                elif isinstance(draft, dict) and draft.get("state") == "skipped":
                    if draft.get("email_check") in ("no_mx", "unchecked"):
                        counts["drafts_mx_blocked"] += 1
                    else:
                        counts["drafts_other_blocked"] += 1
                else:
                    counts["drafts_other_blocked"] += 1
        finally:
            with db.cursor() as cur:
                cur.execute("SELECT pg_advisory_unlock(985402619)")
                cur.fetchone()
        output("CONTACT_RESEARCH: researched=" + str(counts["researched"])
               + "; public_addresses_found=" + str(counts["addresses_found"])
               + "; unsent_drafts_prepared=" + str(counts["drafts_prepared"])
               + "; drafts_mx_blocked=" + str(counts["drafts_mx_blocked"])
               + "; drafts_other_blocked=" + str(counts["drafts_other_blocked"])
               + "; no_unique_address=" + str(counts["not_found"])
               + "; host_cooldown=" + str(counts["host_cooldown"])
               + "; write_conflicts=" + str(counts["write_conflicts"])
               + "; smtp_attempts=0; recipient_details=0")
        return {**counts, "skipped": False}
    finally:
        if own:
            db.close()


if __name__ == "__main__":
    from .research_limits import DailyResearchBudget, DAILY_LIMIT
    raw_batch_size = os.environ.get("CONTACT_RESEARCH_BATCH_SIZE", "25")
    try:
        batch_size = int(raw_batch_size)
    except (TypeError, ValueError):
        raise SystemExit("CONTACT_RESEARCH_BATCH_SIZE must be an integer") from None
    if not 1 <= batch_size <= DAILY_LIMIT:
        raise SystemExit('Production daily limit is 25 websites')
    run(batch_size=batch_size, budget=DailyResearchBudget())
