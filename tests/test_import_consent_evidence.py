import json
import unittest
from datetime import datetime, timezone
from unittest.mock import MagicMock

from leadhunter.import_consent_evidence import parse_document, import_records
from leadhunter.recipient_eligibility import eligible_recipient


class ConsentImportTests(unittest.TestCase):
    now = datetime(2026, 12, 8, 12, tzinfo=timezone.utc)

    def row(self, **changes):
        return dict(email="contact@example.com", evidence_ref="private-proof-01",
                    permission_verified=True, consent_active=True, opted_out=False,
                    consent_granted_at="2026-12-08T09:00:00Z",
                    verified_at="2026-12-08T10:00:00Z", **{}) | changes

    def parse(self, *rows):
        return parse_document(json.dumps({"schema":"consent-business-evidence-v1",
                                          "records":list(rows)}), self.now)

    def test_verified_consent_uses_existing_live_gate(self):
        record = self.parse(self.row())[0]
        env = {"MAIL_FRESH_CONSENT_SINCE":"2026-12-07T03:58:00Z"}
        self.assertTrue(eligible_recipient({"marketing_eligibility":record},
                                           record["recipient"], self.now, env))

    def test_public_address_alone_never_qualifies(self):
        with self.assertRaises(ValueError):
            self.parse(self.row(permission_verified=False))

    def test_reject_duplicate_address_and_future_or_naive_timestamp(self):
        with self.assertRaises(ValueError):
            self.parse(self.row(), self.row())
        for stamp in ("2026-12-09T10:00:00Z", "2026-12-08T10:00:00"):
            with self.assertRaises(ValueError):
                self.parse(self.row(verified_at=stamp))

    def test_withdrawal_never_qualifies(self):
        rec = self.parse(self.row(opted_out=True))[0]
        self.assertTrue(rec["hold"])
        self.assertFalse(eligible_recipient({"marketing_eligibility":rec},
                                            rec["recipient"], self.now))

    def connection(self, rows):
        conn = MagicMock()
        cur = conn.cursor.return_value.__enter__.return_value
        cur.fetchall.return_value = rows
        return conn, cur

    def test_exact_match_import_and_no_mail_history_mutation(self):
        conn, cur = self.connection([("node/1", {})])
        result = import_records(conn, self.parse(self.row()))
        self.assertEqual(result["updated"], 1)
        query, params = cur.execute.call_args.args
        self.assertIn("'{marketing_eligibility}'", query)
        self.assertEqual(params[1], "node/1")
        self.assertNotIn("status=", query)

    def test_existing_optout_and_ambiguous_identity_remain_held(self):
        rec = self.parse(self.row())
        for rows in ([("node/1", {"marketing_eligibility":{"opted_out":True}})],
                     [("node/1", {}), ("node/2", {})]):
            conn, cur = self.connection(rows)
            result = import_records(conn, rec)
            self.assertEqual(result["updated"], 0)
            self.assertEqual(result["held"], 1)
            self.assertEqual(cur.execute.call_count, 2)


if __name__ == "__main__":
    unittest.main()
