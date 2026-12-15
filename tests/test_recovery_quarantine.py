import unittest
from unittest.mock import patch
from leadhunter.recovery_quarantine import candidate_batch, validate_target, MAX_DAILY

class RecoveryQuarantineTests(unittest.TestCase):
    def test_target_isolated(self):
        validate_target("postgresql://user@ep-snowy-lake-bhqvg1df.c-10.eu-central-1.aws.neon.tech/neondb")
        with self.assertRaises(RuntimeError):
            validate_target("postgresql://user@ep-solitary-hat-bhb6umaz.c-10.eu-central-1.aws.neon.tech/neondb")

    def test_bounded_and_pending_identity_keys(self):
        features = {f"node/{i}": ({"id":f"node/{i}", "name":"Test Shop",
                    "email":"TEST@example.invalid", "website":"example.invalid"}, None)
                    for i in range(400)}
        with patch("leadhunter.recovery_quarantine.within_pilot", return_value=features):
            result = candidate_batch(features, {"node/0"}, 999)
            self.assertEqual(len(result), MAX_DAILY)
            self.assertNotIn("node/0", {row[0] for row in result})
            self.assertIn("email:test@example.invalid", result[0][2])
            self.assertIn("site:example.invalid", result[0][2])
            self.assertEqual(len(candidate_batch(features, set(), 3)), 3)
