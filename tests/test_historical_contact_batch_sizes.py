"""Synthetic batch acceptance using the existing offline fake database."""
from datetime import datetime, timezone
from time import perf_counter
from unittest import TestCase
from unittest.mock import patch
from test_historical_contact_research import FakeDB, make
from leadhunter.historical_contact_research import run


class BatchSizes(TestCase):
    def test_10_25_50(self):
        for size in (10, 25, 50):
            with self.subTest(size=size):
                db = FakeDB([make(f"node/{i}", website=f"https://shop{i}.example")
                             for i in range(size + 1)])
                calls = []
                def discover(lead):
                    calls.append(lead["id"])
                    if int(lead["id"].split("/")[1]) % 5 == 0:
                        return lead
                    host = lead["website"].split("://")[1]
                    return {**lead, "email": f"info@{host}",
                            "email_source": lead["website"] + "/contact"}
                started = perf_counter()
                with patch("leadhunter.automatic_mail.AutoMailStore") as store, \
                     patch("smtplib.SMTP_SSL", side_effect=AssertionError("SMTP forbidden")) as smtp:
                    store.return_value.prepare.return_value = {"state": "draft"}
                    out = run(db, discover=discover, batch_size=size,
                              now=datetime(2026, 12, 14, tzinfo=timezone.utc),
                              output=lambda _: None)
                    smtp.assert_not_called()
                self.assertEqual(out["researched"], size)
                self.assertEqual(out["addresses_found"], size - size // 5)
                self.assertEqual(out["not_found"], size // 5)
                self.assertEqual(len(set(calls)), size)
                self.assertEqual(out["write_conflicts"], 0)
                self.assertTrue(all("marketing_eligibility" not in d for d, s in db.rows.values()))
                print(f"SYNTHETIC_RESEARCH: batch={size}; researched={out['researched']}; elapsed_s={perf_counter()-started:.4f}; smtp=0")
