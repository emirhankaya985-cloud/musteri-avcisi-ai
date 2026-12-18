import json
from datetime import datetime, timezone
import unittest

from tools.render_schedule_watchdog import (
    API_ROOT,
    SCAN_WORKFLOW,
    SOURCE_WORKFLOW,
    GMAIL_WORKFLOW,
    NATIONAL_WORKFLOW,
    _expected_slots,
    _matching_runs,
    fallback_needed,
    run,
)


class Response:
    def __init__(self, body=b"", status=200):
        self.body = body
        self.status = status

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def read(self):
        return self.body


class RenderScheduleWatchdogTests(unittest.TestCase):
    def test_dispatches_only_missed_scan_slots_after_grace_around_clock(self):
        before = datetime(2026, 12, 4, 9, 9, tzinfo=timezone.utc)
        self.assertEqual(_expected_slots(before), [])

        source_due = datetime(2026, 12, 4, 9, 12, tzinfo=timezone.utc)
        self.assertEqual(_expected_slots(source_due), [
            (SOURCE_WORKFLOW,
             datetime(2026, 12, 4, 9, 5, tzinfo=timezone.utc)),
        ])

        scan_due = datetime(2026, 12, 4, 9, 25, tzinfo=timezone.utc)
        self.assertEqual(_expected_slots(scan_due), [
            (SOURCE_WORKFLOW,
             datetime(2026, 12, 4, 9, 5, tzinfo=timezone.utc)),
            (SCAN_WORKFLOW,
             datetime(2026, 12, 4, 9, 13, tzinfo=timezone.utc)),
        ])

        midnight_scan_due = datetime(2026, 12, 4, 0, 25,
                                     tzinfo=timezone.utc)
        self.assertEqual(_expected_slots(midnight_scan_due), [
            (SCAN_WORKFLOW,
             datetime(2026, 12, 4, 0, 13, tzinfo=timezone.utc)),
        ])

        last_hour_scan_due = datetime(2026, 12, 4, 23, 40,
                                      tzinfo=timezone.utc)
        self.assertEqual(_expected_slots(last_hour_scan_due), [
            (SCAN_WORKFLOW,
             datetime(2026, 12, 4, 23, 13, tzinfo=timezone.utc)),
            (GMAIL_WORKFLOW,
             datetime(2026, 12, 4, 23, 7, tzinfo=timezone.utc)),
        ])

    def test_daily_national_and_hourly_gmail_recovery_slots(self):
        now = datetime(2026, 12, 4, 1, 40, tzinfo=timezone.utc)
        self.assertEqual(_expected_slots(now), [
            (SCAN_WORKFLOW, now.replace(minute=13)),
            (GMAIL_WORKFLOW, now.replace(minute=7)),
            (NATIONAL_WORKFLOW, now.replace(minute=0)),
        ])
        calls = []
        def opener(request, timeout):
            if request.method == "GET":
                return Response(b'{"workflow_runs": []}')
            calls.append((request.full_url, json.loads(request.data)))
            return Response(status=204)
        run(now, env={"GITHUB_ACTIONS_DISPATCH_TOKEN": "test"}, opener=opener)
        self.assertIn((f"{API_ROOT}/actions/workflows/{NATIONAL_WORKFLOW}/dispatches",
                       {"ref": "main", "inputs": {"shard_index": "auto"}}), calls)
        self.assertTrue(any(GMAIL_WORKFLOW in url for url, _ in calls))

    def test_delayed_watchdog_repairs_only_the_current_gmail_slot(self):
        for minute in (41, 46, 59):
            with self.subTest(minute=minute):
                now = datetime(2026, 12, 4, 1, minute, tzinfo=timezone.utc)
                self.assertEqual(_expected_slots(now), [
                    (GMAIL_WORKFLOW, now.replace(minute=7)),
                ])
        for minute in (0, 6, 39):
            with self.subTest(minute=minute):
                now = datetime(2026, 12, 4, 2, minute, tzinfo=timezone.utc)
                self.assertEqual(_expected_slots(now), [])

    def test_delayed_gmail_watchdog_never_duplicates_a_covered_slot(self):
        now = datetime(2026, 12, 4, 1, 46, tzinfo=timezone.utc)
        for event, status, conclusion, wants_dispatch in [
            ("schedule", "completed", "failure", True),
            ("schedule", "pending", None, False),
            ("schedule", "requested", None, False),
            ("schedule", "completed", "success", False),
            ("workflow_dispatch", "completed", "failure", False),
        ]:
            with self.subTest(event=event, status=status, conclusion=conclusion):
                calls = []
                def opener(request, timeout):
                    calls.append((request.method, request.full_url))
                    return Response(json.dumps({"workflow_runs": [{
                        "event": event, "status": status,
                        "conclusion": conclusion, "head_branch": "main",
                        "created_at": "2026-12-04T01:27:00Z",
                    }]}).encode())
                run(now, env={"GITHUB_ACTIONS_DISPATCH_TOKEN": "test"},
                    opener=opener, output=lambda _msg: None)
                self.assertTrue(all(GMAIL_WORKFLOW in url for _, url in calls))
                self.assertEqual([method for method, _ in calls],
                                 ["GET", "POST"] if wants_dispatch else ["GET"])

    def test_run_matching_is_limited_to_main_and_expected_slot(self):
        slot = datetime(2026, 12, 4, 9, 13, tzinfo=timezone.utc)
        payload = {"workflow_runs": [
            {"event": "schedule", "head_branch": "main",
             "created_at": "2026-12-04T09:14:00Z", "status": "completed",
             "conclusion": "success"},
            {"event": "push", "head_branch": "main",
             "created_at": "2026-12-04T09:15:00Z", "status": "completed",
             "conclusion": "success"},
            {"event": "schedule", "head_branch": "other",
             "created_at": "2026-12-04T09:16:00Z", "status": "completed",
             "conclusion": "success"},
            {"event": "schedule", "head_branch": "main",
             "created_at": "2026-12-04T10:13:00Z", "status": "completed",
             "conclusion": "success"},
        ]}
        self.assertEqual(len(_matching_runs(payload, slot)), 1)

    def test_fallback_skips_pending_or_successful_runs_and_never_repeats_dispatch(self):
        self.assertTrue(fallback_needed([]))
        self.assertFalse(fallback_needed([{
            "event": "schedule", "status": "in_progress",
        }]))
        self.assertFalse(fallback_needed([{
            "event": "schedule", "status": "completed",
            "conclusion": "success",
        }]))
        self.assertTrue(fallback_needed([{
            "event": "schedule", "status": "completed",
            "conclusion": "failure",
        }]))
        self.assertFalse(fallback_needed([{
            "event": "workflow_dispatch", "status": "completed",
            "conclusion": "failure",
        }]))

    def test_missing_token_fails_before_network(self):
        called = []
        with self.assertRaisesRegex(RuntimeError, "DISPATCH_TOKEN is required"):
            run(datetime(2026, 12, 4, 9, 25, tzinfo=timezone.utc),
                env={}, opener=lambda *_a, **_k: called.append(True))
        self.assertEqual(called, [])

    def test_only_missing_source_and_scan_workflows_are_dispatched(self):
        calls = []

        def opener(request, timeout):
            calls.append((request.method, request.full_url))
            if request.method == "GET":
                return Response(json.dumps({"workflow_runs": []}).encode())
            return Response(status=204)

        messages = []
        run(datetime(2026, 12, 4, 9, 25, tzinfo=timezone.utc),
            env={"GITHUB_ACTIONS_DISPATCH_TOKEN": "dummy-test-token"},
            opener=opener, output=messages.append)

        posts = [url for method, url in calls if method == "POST"]
        self.assertEqual(posts, [
            f"{API_ROOT}/actions/workflows/{SOURCE_WORKFLOW}/dispatches",
            f"{API_ROOT}/actions/workflows/{SCAN_WORKFLOW}/dispatches",
        ])
        self.assertFalse(any("execute-outreach" in url for url in posts))
        self.assertTrue(all("dummy-test-token" not in msg for msg in messages))


if __name__ == "__main__":
    unittest.main()
