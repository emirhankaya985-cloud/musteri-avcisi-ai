"""Bounded, append-only recovery staging; never touches historical or live CRM rows."""
import json
import os
import sys
from datetime import datetime, timezone
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from .incremental_discovery import within_pilot
from .mail_tracking import identity_keys, normalized_email
from .review_private import connect_private_database, OSM_ID
from .snapshot_coverage import parse_pilot, safe_metadata

RECOVERY_HOST = "ep-snowy-lake-bhqvg1df"
MAX_DAILY = 200
MAX_TOTAL = 2000
MAX_BYTES = 8192
TZ = ZoneInfo("Europe/Istanbul")


def validate_target(url):
    host = (urlsplit(url or "").hostname or "").split(".")[0]
    if host not in (RECOVERY_HOST, RECOVERY_HOST + "-pooler"):
        raise RuntimeError("Recovery staging target mismatch; no writes")


def candidate_batch(features, existing, capacity):
    selected = within_pilot(features)
    result = []
    for osm_id, (lead, _) in sorted(selected.items()):
        if len(result) >= min(MAX_DAILY, capacity):
            break
        if osm_id in existing:
            continue
        if not OSM_ID.fullmatch(osm_id) or lead.get("id") != osm_id:
            raise RuntimeError("Invalid source identity")
        body = json.dumps(lead, ensure_ascii=False, allow_nan=False)
        if len(body.encode("utf-8")) > MAX_BYTES:
            continue
        keys = identity_keys(lead)
        email = normalized_email(lead.get("email"))
        if email:
            keys.add("email:" + email)
        keys.add("osm:" + osm_id)
        result.append((osm_id, body, sorted(keys)))
    return result


def connect(env):
    url = env.get("REVIEW_DATABASE_URL")
    validate_target(url)
    return connect_private_database(url)


def today():
    return datetime.now(timezone.utc).astimezone(TZ).date()


def due(db):
    with db.cursor() as cur:
        cur.execute("SELECT to_regclass('public.recovery_candidate_quarantine'), "
                    "to_regclass('public.recovery_candidate_runs')")
        a, b = cur.fetchone()
        if not a and not b:
            return True
        if not a or not b:
            raise RuntimeError("Incomplete quarantine schema; stop")
        cur.execute("SELECT EXISTS(SELECT 1 FROM public.recovery_candidate_runs WHERE run_day=%s), "
                    "(SELECT count(*) FROM public.recovery_candidate_quarantine)", (today(),))
        done, count = cur.fetchone()
        return not done and count < MAX_TOTAL


def preflight(env=None):
    env = os.environ if env is None else env
    with connect(env) as db:
        return due(db)


def run(env=None):
    env = os.environ if env is None else env
    run_id, digest, source_at, pbf = safe_metadata(env)
    with connect(env) as db:
        if not due(db):
            print("RECOVERY_QUARANTINE: skipped; daily or total budget reached; smtp=0")
            return
        features, _ = parse_pilot(pbf)
        with db.transaction(), db.cursor() as cur:
            cur.execute("SELECT pg_advisory_xact_lock(985402618)")
            cur.execute("""CREATE TABLE IF NOT EXISTS public.recovery_candidate_quarantine (
                osm_id text PRIMARY KEY, lead_data jsonb NOT NULL,
                identity_keys text[] NOT NULL, snapshot_sha256 text NOT NULL,
                source_data_at timestamptz NOT NULL, discovered_at timestamptz NOT NULL DEFAULT now(),
                reconciliation_state text NOT NULL DEFAULT 'pending_old_history'
                    CHECK (reconciliation_state = 'pending_old_history'))""")
            cur.execute("""CREATE TABLE IF NOT EXISTS public.recovery_candidate_runs (
                run_day date PRIMARY KEY, github_run_id text NOT NULL,
                snapshot_sha256 text NOT NULL, source_data_at timestamptz NOT NULL,
                staged_count integer NOT NULL CHECK (staged_count BETWEEN 0 AND 200))""")
            if not due(db):
                print("RECOVERY_QUARANTINE: skipped; daily or total budget reached; smtp=0")
                return
            cur.execute("SELECT osm_id FROM public.recovery_candidate_quarantine ORDER BY osm_id LIMIT 2001")
            existing = {r[0] for r in cur.fetchall()}
            if len(existing) >= MAX_TOTAL:
                return
            batch = candidate_batch(features, existing, MAX_TOTAL-len(existing))
            for osm_id, body, keys in batch:
                cur.execute("INSERT INTO public.recovery_candidate_quarantine "
                            "(osm_id,lead_data,identity_keys,snapshot_sha256,source_data_at) "
                            "VALUES (%s,%s::jsonb,%s,%s,%s) ON CONFLICT(osm_id) DO NOTHING",
                            (osm_id, body, keys, digest, source_at))
            cur.execute("INSERT INTO public.recovery_candidate_runs "
                        "(run_day,github_run_id,snapshot_sha256,source_data_at,staged_count) "
                        "VALUES (%s,%s,%s,%s,%s)", (today(),run_id,digest,source_at,len(batch)))
        print(f"RECOVERY_QUARANTINE: staged={len(batch)}; pending_old_history=1; "
              "crm_writes=0; outbound_business_mail=0; source_coverage_not_claimed=1")


if __name__ == "__main__":
    if "--preflight" in sys.argv:
        print("true" if preflight() else "false")
    else:
        run()
