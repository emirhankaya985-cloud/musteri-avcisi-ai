"""Atomically admit at most one production scanner in each UTC hour.

Both native GitHub and an external dispatcher must use this gate before a
scan, so a delayed scheduled event cannot duplicate a fallback run.
"""
import os

from .review_private import connect_private_database
from .scan_attempts import RUN_ID


def claim(env=None, connection=None, output=print):
    env = os.environ if env is None else env
    run_id = str(env.get("GITHUB_RUN_ID", ""))
    if not RUN_ID.fullmatch(run_id):
        raise RuntimeError("Valid GitHub run ID required for scan slot claim")
    own = connection is None
    if own and not env.get("REVIEW_DATABASE_URL"):
        raise RuntimeError("Private database required for scan slot claim")
    conn = (connect_private_database(env["REVIEW_DATABASE_URL"])
            if own else connection)
    try:
        with conn.transaction():
            with conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO owner_scan_slots (slot_hour,scan_run_id) "
                    "VALUES (date_trunc('hour', now() AT TIME ZONE 'UTC') "
                    "AT TIME ZONE 'UTC',%s) "
                    "ON CONFLICT DO NOTHING RETURNING slot_hour", (run_id,))
                admitted = cur.fetchone() is not None
    finally:
        if own:
            conn.close()
    output("SCAN_SLOT: " + ("claimed" if admitted else "already_claimed"))
    path = env.get("GITHUB_OUTPUT")
    if path:
        with open(path, "a", encoding="utf-8") as stream:
            stream.write("should_run=" + str(admitted).lower() + "\n")
    return admitted


if __name__ == "__main__":
    claim()
