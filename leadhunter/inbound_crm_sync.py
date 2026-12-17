"""Transfer only the private anonymous aggregate contract, never contact data."""
import os
import re
from .review_private import connect_private_database


def safe_failure_category(exc):
    """Return a fixed label; never log database messages or connection strings."""
    if type(exc) is RuntimeError and str(exc) == "Private review database connection failed; details redacted":
        return "connection_unavailable"
    state = getattr(exc, "sqlstate", None)
    if state == "42883":
        return "missing_function"
    if state == "42P01":
        return "missing_relation"
    if state == "42501":
        return "insufficient_privilege"
    if isinstance(state, str) and re.fullmatch(r"[0-9A-Z]{5}", state):
        return {"08": "connection", "53": "resource_limit", "57": "server_unavailable",
                "40": "transaction_rollback"}.get(state[:2], "database_error")
    return "unclassified"


def run(connection=None, env=None, output=print):
    own = connection is None
    db = connection if connection is not None else connect_private_database(
        (os.environ if env is None else env).get('REVIEW_DATABASE_URL'))
    try:
        with db.transaction():
            with db.cursor() as cur:
                cur.execute("SET LOCAL statement_timeout='30s'")
                cur.execute('SELECT source_rows,source_total FROM public.owner_sync_inbound_aggregates()')
                row = cur.fetchone()
                if (not row or len(row)!=2 or any(type(x) is not int or x<0 for x in row)):
                    raise RuntimeError('Invalid inbound aggregate result')
        output(f'INBOUND_CRM_SYNC: source_rows={row[0]}; source_total={row[1]}; smtp=0; personal_rows=0')
        return row
    finally:
        if own:
            db.close()


if __name__ == '__main__':
    try:
        run()
    except Exception as exc:
        raise SystemExit('INBOUND_CRM_SYNC failed; category=' +
                         safe_failure_category(exc) + '; details redacted') from None

