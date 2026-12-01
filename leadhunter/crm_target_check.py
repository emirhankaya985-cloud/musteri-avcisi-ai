"""Manual, read-only check of the CRM database configured for Actions."""

import os


REQUIRED_TABLES = (
    "owner_leads",
    "owner_duplicate_review_pairs",
    "owner_daily_report_receipts",
    "owner_province_scan_coverage",
)


def verdict(database, present):
    count = sum(present)
    summary = (f"CRM_TARGET: database={database}; required_tables={count}/4; "
               "smtp_sent=0; db_writes=0")
    return summary, bool(database and len(present) == 4 and all(present))


def main():
    dsn = os.environ.get("REVIEW_DATABASE_URL")
    if not dsn:
        raise SystemExit("CRM_TARGET: BLOCKED; REVIEW_DATABASE_URL is absent")

    import psycopg

    with psycopg.connect(dsn, connect_timeout=10) as conn:
        with conn.cursor() as cur:
            cur.execute("SET TRANSACTION READ ONLY")
            cur.execute("SELECT current_database()")
            database = cur.fetchone()[0]
            cur.execute("SELECT " + ", ".join(
                "to_regclass('public." + table + "')" for table in REQUIRED_TABLES))
            present = [item is not None for item in cur.fetchone()]

    summary, healthy = verdict(database, present)
    print(summary)
    if not healthy:
        raise SystemExit("CRM_TARGET: BLOCKED; required CRM schema is absent")
    print("CRM_TARGET: PASS; required CRM tables verified")


if __name__ == "__main__":
    main()
