import unittest

from leadhunter.mail_watch import summarize_observed_notices


class MailWatchObservabilityTests(unittest.TestCase):
    def test_empty_scan(self):
        self.assertEqual(summarize_observed_notices([]),
                         {"failed": 0, "delayed": 0, "replies": 0})

    def test_observed_notices_are_counted_without_exposing_payloads(self):
        notices = [
            ("private@example.invalid", "failed"),
            ("private@example.invalid", "failed"),
            ("private@example.invalid", "delayed"),
            ("private@example.invalid", "reply:reference"),
            ("private@example.invalid", "unknown"),
            ("incomplete",),
        ]
        self.assertEqual(summarize_observed_notices(notices),
                         {"failed": 2, "delayed": 1, "replies": 1})


if __name__ == "__main__":
    unittest.main()
