"""Conservative cross-OSM company similarity queue in private Neon.

Equal names across branches are review candidates, NOT merged businesses.
No SMTP, Telegram, public GitHub identifiers or customer data are emitted.
"""
import json
import os
import re
import unicodedata
from collections import defaultdict
from itertools import combinations
from urllib.parse import urlsplit

from .review_private import connect_private_database
from .duplicate_confidence import score_pair

REASONS=frozenset((
    "same_first_party_domain","same_phone",
    "same_name_address","same_name_category_review"))
SHARED_HOSTS=frozenset((
    "facebook.com","m.facebook.com","instagram.com","tiktok.com",
    "wa.me","whatsapp.com","linktr.ee","bit.ly","tinyurl.com",
    "sites.google.com","maps.google.com","google.com",
    "youtube.com","x.com","twitter.com","business.site",
    "wixsite.com","blogspot.com","wordpress.com",
    "kolayrandevu.com"))
MAX_CANDIDATE_PAIRS=250000
WRITE_BATCH_SIZE=500
MAX_GROUP_MEMBERS=250
MAX_CRM_READ_ROWS=5000
MAX_GEO_READ_ROWS=20000


def normalized(value):
    text=unicodedata.normalize("NFKC",str(value or "")).casefold()
    text=re.sub(r"[^\w]+"," ",text,flags=re.UNICODE)
    return " ".join(text.split())


def domain(value):
    raw=str(value or "").strip()
    if not raw or len(raw)>300:
        return None
    try:
        split=urlsplit(raw if "://" in raw else "https://"+raw)
        hostname=(split.hostname or "").casefold().rstrip(".")
        if hostname.startswith("www."):
            hostname=hostname[4:]
        if (not hostname or "." not in hostname or
                hostname in SHARED_HOSTS or hostname.endswith(".facebook.com")
                or hostname.endswith(".instagram.com")
                or hostname.endswith(".wixsite.com")):
            return None
        return hostname
    except ValueError:
        return None


def phone(value):
    raw=re.sub(r"[^0-9]+","",str(value or ""))
    if len(raw)==11 and raw.startswith("0"):
        raw="90"+raw[1:]
    elif len(raw)==10 and raw.startswith("5"):
        raw="90"+raw
    return raw if 10<=len(raw)<=15 else None


def candidates(rows, *, quarantine=None):
    """Return {sorted(id_a,id_b): set(safe reason labels)}.

    Uses robust signals when present; exact name/category-only is a weak
    candidate requiring manual review and never permits an automatic merge.
    """
    buckets=defaultdict(set)
    for lead_id,raw in rows:
        if not isinstance(lead_id,str) or not 0<len(lead_id)<=200:
            raise ValueError("Private lead has invalid identifier")
        data=json.loads(raw) if isinstance(raw,str) else raw
        if not isinstance(data,dict):
            raise ValueError("Private lead JSON is not an object")
        name=normalized(data.get("name"))
        category=normalized(data.get("category"))
        address=normalized(data.get("address"))
        host=domain(data.get("website"))
        telephone=phone(data.get("phone"))
        if host:
            buckets[("same_first_party_domain",host)].add(lead_id)
        if telephone:
            buckets[("same_phone",telephone)].add(lead_id)
        if name and category and len(name)>=4:
            buckets[("same_name_category_review",name,category)].add(lead_id)
            if address and len(address)>=6:
                buckets[("same_name_address",name,address,category)].add(lead_id)
    pairs=defaultdict(set)
    withheld_membership=defaultdict(set)
    for key,values in sorted(buckets.items()):
        if len(values)<2:
            continue
        # Never enumerate crowded groups. Strict callers still fail closed;
        # bounded sync records a redacted manual-review handoff instead.
        if len(values)>MAX_GROUP_MEMBERS:
            if quarantine is None:
                raise RuntimeError("Duplicate group exceeds safe review limit")
            size=len(values)
            stats=quarantine.setdefault(key[0],{"groups":0,"max_members":0})
            stats["groups"]+=1
            stats["max_members"]=max(stats["max_members"],size)
            for member in values:
                withheld_membership[member].add(key)
            continue
        for left,right in combinations(sorted(values),2):
            pairs[(left,right)].add(key[0])
            if len(pairs)>MAX_CANDIDATE_PAIRS:
                raise RuntimeError("Duplicate review candidate volume exceeds safe limit")
    for (left,right), evidence in pairs.items():
        if left in withheld_membership and right in withheld_membership:
            evidence.update(key[0] for key in withheld_membership[left] & withheld_membership[right])
    return {pair:tuple(sorted(evidence)) for pair,evidence in pairs.items()}


def _write_batch(cur,batch):
    cur.execute(
        "INSERT INTO owner_duplicate_review_pairs "
        "(lead_a,lead_b,evidence,confidence_score,confidence_details) "
        "SELECT lead_a,lead_b,evidence,confidence_score,confidence_details "
        "FROM jsonb_to_recordset(%s::jsonb) AS x("
        "lead_a text,lead_b text,evidence text[],confidence_score smallint,"
        "confidence_details jsonb) WHERE true "
        "ON CONFLICT(lead_a,lead_b) DO UPDATE SET "
        "evidence=EXCLUDED.evidence,"
        "confidence_score=EXCLUDED.confidence_score,"
        "confidence_details=EXCLUDED.confidence_details,"
        "last_observed_at=now()",
        (json.dumps(batch,sort_keys=True),))


def sync(conn,output=print):
    with conn.cursor() as cur:
        # Only fields used by duplicate matching cross the database boundary.
        # Full lead_data can contain large contact-research and mail-history JSON;
        # downloading it on every hourly run needlessly consumes Neon egress.
        cur.execute(
            "SELECT osm_id,jsonb_build_object("
            "'name',CASE WHEN length(lead_data->>'name')<=512 "
            "THEN lead_data->>'name' END,"
            "'category',CASE WHEN length(lead_data->>'category')<=128 "
            "THEN lead_data->>'category' END,"
            "'address',CASE WHEN length(lead_data->>'address')<=1024 "
            "THEN lead_data->>'address' END,"
            "'website',CASE WHEN length(lead_data->>'website')<=512 "
            "THEN lead_data->>'website' END,"
            "'phone',CASE WHEN length(lead_data->>'phone')<=128 "
            "THEN lead_data->>'phone' END) "
            "FROM owner_leads ORDER BY osm_id LIMIT %s", (MAX_CRM_READ_ROWS+1,))
        rows=cur.fetchall()
        if len(rows)>MAX_CRM_READ_ROWS:
            raise RuntimeError("CRM duplicate read cap exceeded; incremental review required")
    quarantine={}
    pair_map=candidates(rows,quarantine=quarantine)
    with conn.transaction():
        with conn.cursor() as cur:
            cur.execute("SELECT pg_advisory_xact_lock(785632014)")
            # Location evidence is an independent signal. Its absence stays
            # unknown and never lowers/raises the identity score.
            cur.execute("SELECT lead_a,lead_b,location_band "
                        "FROM owner_duplicate_geo_evidence LIMIT %s", (MAX_GEO_READ_ROWS+1,))
            geo_rows=cur.fetchall()
            if len(geo_rows)>MAX_GEO_READ_ROWS:
                raise RuntimeError("Duplicate geometry read cap exceeded; incremental review required")
            location_bands={(a,b):band for a,b,band in geo_rows}
            cur.execute("SELECT count(*) FROM owner_duplicate_review_pairs")
            before=int(cur.fetchone()[0])
            # Bulk inserts retain exact pair evidence and human review states.
            # A bounded batch avoids a separate database round trip per pair.
            batch=[]
            for (a,b),reasons in sorted(pair_map.items()):
                confidence,details=score_pair(
                    reasons,location_bands.get((a,b)))
                batch.append({"lead_a":a,"lead_b":b,"evidence":list(reasons),
                              "confidence_score":confidence,
                              "confidence_details":details})
                if len(batch)>=WRITE_BATCH_SIZE:
                    _write_batch(cur,batch)
                    batch=[]
            if batch:
                _write_batch(cur,batch)
            cur.execute("SELECT count(*) FROM owner_duplicate_review_pairs")
            after=int(cur.fetchone()[0])
    if quarantine:
        output("::warning title=Company duplicate review is partial::Oversized groups require manual review. No records were merged or removed.")
    state="partial_manual_review_required" if quarantine else "complete"
    output("COMPANY_DUPLICATES: queue_state="+state+
           "; quarantined_oversized_groups="+str(sum(x["groups"] for x in quarantine.values()))+
           "; quarantine_summary="+json.dumps(quarantine,sort_keys=True,separators=(",",":"))+
           "; pairs_detected="+str(len(pair_map))+
           "; new_private_review_pairs="+str(after-before)+
           "; automatically_merged=0; outbound_business_mail=0")
    return len(pair_map), after-before


def run(env=None,output=print,conn=None):
    env=os.environ if env is None else env
    owned=conn is None
    db=connect_private_database(env.get("REVIEW_DATABASE_URL")) if owned else conn
    try:
        return sync(db,output)
    finally:
        if owned:
            db.close()


if __name__=="__main__":
    run()
