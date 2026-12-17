from contextlib import contextmanager
from datetime import date
from unittest import TestCase
from unittest.mock import patch
from leadhunter.research_limits import DailyResearchBudget, SiteDeadline
from leadhunter.inbound_crm_sync import run

class DB:
    def __init__(self, result=(0,0)):
        self.result = result
        self.rows = set()
        self.closed = False
    @contextmanager
    def transaction(self):
        yield
    @contextmanager
    def cursor(self):
        yield self
    def execute(self, sql, params=None):
        if sql.startswith('SELECT host_digest'):
            self.reply = [(x,) for x in self.rows]
        elif sql.startswith('INSERT INTO owner_research_daily_claims'):
            _, digest, _, cap = params
            self.reply = None
            if digest not in self.rows and len(self.rows)<cap:
                self.rows.add(digest)
                self.reply = (digest,)
        elif sql.startswith('SELECT source_rows'):
            self.reply = self.result
        elif not (sql.startswith('SET LOCAL') or sql.startswith('SELECT pg_advisory')):
            raise AssertionError('Unexpected SQL')
    def fetchone(self):
        return self.reply
    def fetchall(self):
        return self.reply

class ResearchBudgetTests(TestCase):
    def test_persistent_daily_cap_and_resume(self):
        db = DB()
        day = date(2026,12,14)
        b = DailyResearchBudget(day=day)
        b.load(db)
        for i in range(15):
            self.assertTrue(b.claim(db,f'shop{i}.example'))
        b = DailyResearchBudget(day=day)
        b.load(db)
        self.assertEqual(b.remaining,10)
        self.assertFalse(b.claim(db,'shop0.example'))
        for i in range(15,25):
            self.assertTrue(b.claim(db,f'shop{i}.example'))
        self.assertEqual(b.remaining,0)
        self.assertFalse(b.claim(db,'shop25.example'))

    def test_budget_and_timeout(self):
        seconds = [0]
        b = DailyResearchBudget(clock=lambda:seconds[0])
        self.assertTrue(b.can_start())
        seconds[0]=370
        self.assertFalse(b.can_start())
        with patch('leadhunter.research_limits.signal.signal',return_value=None), patch('leadhunter.research_limits.signal.setitimer'):
            def timeout(_):
                raise SiteDeadline()
            with self.assertRaises(SiteDeadline):
                b.examine(timeout,{})

class SyncTests(TestCase):
    def test_real_contract_shape_and_idempotent_invocation(self):
        db = DB((3,8))
        self.assertEqual(run(db,output=lambda _:None),(3,8))
        self.assertEqual(run(db,output=lambda _:None),(3,8))
    def test_zero_is_valid_and_bad_result_fails(self):
        self.assertEqual(run(DB(),output=lambda _:None),(0,0))
        with self.assertRaises(RuntimeError):
            run(DB((-1,1)),output=lambda _:None)

class FailureCategoryTests(TestCase):
    def test_known_sqlstates_are_redacted(self):
        from leadhunter.inbound_crm_sync import safe_failure_category
        for state, label in [('42883','missing_function'), ('42P01','missing_relation'),
                             ('42501','insufficient_privilege'), ('53300','resource_limit'),
                             ('08006','connection'), ('XXXXX','database_error')]:
            error = RuntimeError('secret connection details')
            error.sqlstate = state
            self.assertEqual(safe_failure_category(error), label)
        self.assertEqual(safe_failure_category(RuntimeError('secret')), 'unclassified')
        self.assertEqual(safe_failure_category(RuntimeError(
            'Private review database connection failed; details redacted')), 'connection_unavailable')

