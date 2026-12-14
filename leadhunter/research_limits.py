"""Production-only durable daily claims and bounded research time."""
import hashlib
import signal
from time import monotonic
from datetime import datetime
from zoneinfo import ZoneInfo

DAILY_LIMIT = 25
WORK_BUDGET_SECONDS = 390  # leave 30s for graceful cleanup within 420s runner cap
SITE_BUDGET_SECONDS = 25


class SiteDeadline(BaseException):
    """Bypass the crawler's ordinary exception handlers; no false no-contact result."""


class DailyResearchBudget:
    def __init__(self, *, clock=monotonic, day=None):
        self.clock = clock
        self.deadline = clock() + WORK_BUDGET_SECONDS
        self.day = day or datetime.now(ZoneInfo('Europe/Istanbul')).date()
        self.claimed = set()

    @staticmethod
    def digest(host):
        return hashlib.sha256(host.encode('utf-8')).hexdigest()

    @property
    def remaining(self):
        return max(0, DAILY_LIMIT - len(self.claimed))

    def previously_claimed(self, host):
        return self.digest(host) in self.claimed

    def can_start(self):
        return self.remaining >= 0 and self.clock() + SITE_BUDGET_SECONDS < self.deadline

    def load(self, db):
        with db.cursor() as cur:
            cur.execute('SELECT host_digest FROM owner_research_daily_claims WHERE research_day=%s', (self.day,))
            self.claimed = {row[0] for row in cur.fetchall()}

    def claim(self, db, host):
        # Caller holds the worker's session advisory lock. Transaction and
        # SQL count guard also protect quota against overlapping retries.
        digest = self.digest(host)
        if not self.remaining or digest in self.claimed:
            return False
        with db.transaction():
            with db.cursor() as cur:
                cur.execute('SELECT pg_advisory_xact_lock(985402621)')
                cur.execute(
                    'INSERT INTO owner_research_daily_claims(research_day,host_digest) '
                    'SELECT %s,%s WHERE (SELECT count(*) FROM owner_research_daily_claims '
                    'WHERE research_day=%s)<%s ON CONFLICT DO NOTHING RETURNING host_digest',
                    (self.day,digest,self.day,DAILY_LIMIT))
                saved = cur.fetchone() is not None
        if saved:
            self.claimed.add(digest)
        return saved

    def examine(self, discover, lead):
        def alarm(signum, frame):
            raise SiteDeadline()
        old = signal.signal(signal.SIGALRM, alarm)
        try:
            signal.setitimer(signal.ITIMER_REAL,
                             min(SITE_BUDGET_SECONDS,max(0.001,self.deadline-self.clock())))
            return discover(lead)
        finally:
            signal.setitimer(signal.ITIMER_REAL,0)
            signal.signal(signal.SIGALRM,old)
