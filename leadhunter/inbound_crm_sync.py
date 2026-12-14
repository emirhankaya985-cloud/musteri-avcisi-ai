"""Transfer only the private anonymous aggregate contract, never contact data."""
import os
from .review_private import connect_private_database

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
    except Exception:
        raise SystemExit('INBOUND_CRM_SYNC failed; details redacted') from None
