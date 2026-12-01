import unittest

from leadhunter.crm_target_check import REQUIRED_TABLES, verdict


class CrmTargetCheckTests(unittest.TestCase):
    def test_existing_historical_database_is_accepted_by_schema(self):
        summary, healthy = verdict("neondb", [True] * len(REQUIRED_TABLES))
        self.assertTrue(healthy)
        self.assertIn("required_tables=4/4", summary)

    def test_empty_or_partial_database_is_blocked(self):
        for present in ([False] * 4, [True, True, False, True]):
            _summary, healthy = verdict("musteri_avcisi_live", present)
            self.assertFalse(healthy)


if __name__ == "__main__":
    unittest.main()
