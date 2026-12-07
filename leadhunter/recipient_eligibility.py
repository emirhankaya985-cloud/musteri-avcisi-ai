"""Fail-closed per-recipient commercial email eligibility.

The OSM listing of a business address and existence of MX records are NOT
evidence of current permission or recipient opt-out status. Eligibility may
only be imported from a verified owner/provider record into PRIVATE Postgres.
"""
from datetime import datetime, timedelta, timezone
from .mail_tracking import normalized_email


def fresh_consent_since(env):
    """An explicit UTC cutoff for a consent-only recovery campaign."""
    raw = env.get("MAIL_FRESH_CONSENT_SINCE")
    if not isinstance(raw, str) or not raw:
        return None
    try:
        timestamp = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        if timestamp.tzinfo is None or timestamp.utcoffset() != timedelta(0):
            return None
        return timestamp
    except (ValueError, OverflowError):
        return None


def eligible_recipient(lead, recipient, now=None, env=None):
    info = lead.get("marketing_eligibility") if isinstance(lead, dict) else None
    if not isinstance(info, dict):
        return False
    # Any prior attempt with uncertain/sending/accepted SMTP status, or
    # delivery failure/delay, blocks a fresh automatic claim on this lead.
    # Fresh marketing permission is NOT permission to resend a bounce.
    for key in ("_auto_mail", "_mail"):
        record = lead.get(key) or {}
        if not isinstance(record, dict):
            return False
        feedback = record.get("delivery_feedback") or {}
        if not isinstance(feedback, dict):
            return False
        if record.get("state") in ("sending", "accepted", "uncertain"):
            return False
        if feedback.get("state") in ("failed", "delayed"):
            return False
    recipient = normalized_email(recipient)
    if not recipient or normalized_email(info.get("recipient")) != recipient:
        return False
    if info.get("opted_out") is not False:
        return False
    # A private evidence import may explicitly hold a recipient even when
    # other verification fields remain present from an earlier check.
    if info.get("hold") is True:
        return False
    evidence = info.get("evidence_ref")
    if not isinstance(evidence, str) or not 8 <= len(evidence) <= 256:
        return False
    verified = info.get("verified_at")
    if not isinstance(verified, str):
        return False
    try:
        timestamp = datetime.fromisoformat(verified.replace("Z", "+00:00"))
    except (ValueError, OverflowError):
        return False
    if timestamp.tzinfo is None:
        return False
    now = now or datetime.now(timezone.utc)
    age = now - timestamp.astimezone(timezone.utc)
    if age < timedelta(0):
        return False
    route = info.get("route")
    if env is not None and env.get("MAIL_FRESH_CONSENT_SINCE"):
        cutoff = fresh_consent_since(env)
        if cutoff is None or route != "consent":
            return False
        granted = info.get("consent_granted_at")
        if not isinstance(granted, str):
            return False
        try:
            grant = datetime.fromisoformat(granted.replace("Z", "+00:00"))
        except (ValueError, OverflowError):
            return False
        if grant.tzinfo is None or not cutoff <= grant <= timestamp <= now:
            return False
    if route == "consent":
        return info.get("consent_active") is True and age <= timedelta(days=30)
    if route == "iys_verified_business":
        # A public OSM shop tag alone does not prove legal merchant status.
        # IYS status must have been checked externally by the sender.
        return (info.get("merchant_verified") is True
                and info.get("iys_registered") is True
                and info.get("iys_rejected") is False
                and age <= timedelta(hours=24))
    return False
