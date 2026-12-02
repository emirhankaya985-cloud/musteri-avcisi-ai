"""Offline checks for the conditional scheduler; no GitHub requests."""
import unittest
from datetime import datetime, timezone

from tools.render_schedule_dispatch import run


class RenderScheduleDispatchTests(unittest.TestCase):
    def test_dispatches_only_missing_main_workflow_with_mail_disabled(self):
        calls = []

        def fake_get(url, token, *, payload=None):
            calls.append((url, token, payload))
            if payload is not None:
                return None
            if "lead-digest.yml" in url:
                return {"workflow_runs": [{"head_branch": "feature", "created_at":
                         "2026-12-02T10:01:00Z"}]}
            return {"workflow_runs": [{"head_branch": "main", "created_at":
                     "2026-12-02T10:07:00Z"}]}

        run(datetime(2026, 12, 2, 10, 45, tzinfo=timezone.utc),
            env={"GITHUB_ACTIONS_DISPATCH_TOKEN": "dummy"}, get=fake_get,
            output=lambda _: None)
        posts = [call for call in calls if call[2] is not None]
        self.assertEqual(len(posts), 1)
        self.assertIn("lead-digest.yml/dispatches", posts[0][0])
        self.assertEqual(posts[0][2]["inputs"], {"outreach_enabled": "false"})

    def test_missing_token_fails_without_network(self):
        with self.assertRaises(RuntimeError):
            run(datetime(2026, 12, 2, 10, 45, tzinfo=timezone.utc),
                env={}, get=lambda *_args, **_kwargs: self.fail("network used"))


if __name__ == "__main__":
    unittest.main()
