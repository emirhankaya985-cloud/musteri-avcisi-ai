"""The scheduler gate must never admit a second run in one slot."""
import tempfile
import unittest
from pathlib import Path

from leadhunter.scan_slot_claim import claim


class _Cursor:
    def __init__(self, admitted):
        self.admitted = admitted

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def execute(self, sql, params):
        assert "ON CONFLICT DO NOTHING RETURNING slot_hour" in sql
        assert params == ("123456",)

    def fetchone(self):
        return ("slot",) if self.admitted else None


class _Connection:
    def __init__(self, admitted):
        self.admitted = admitted

    def transaction(self):
        return self

    def cursor(self):
        return _Cursor(self.admitted)

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class ScanSlotClaimTests(unittest.TestCase):
    def test_first_run_admitted_and_duplicate_skipped(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "output"
            env = {"GITHUB_RUN_ID": "123456", "GITHUB_OUTPUT": str(path)}
            self.assertTrue(claim(env, _Connection(True), output=lambda _: None))
            self.assertFalse(claim(env, _Connection(False), output=lambda _: None))
            self.assertEqual(path.read_text(),
                             "should_run=true\nshould_run=false\n")

    def test_missing_run_or_database_fails_closed(self):
        with self.assertRaises(RuntimeError):
            claim({}, _Connection(True))
        with self.assertRaises(RuntimeError):
            claim({"GITHUB_RUN_ID": "123456"})
