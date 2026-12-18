"""Backstop missing GitHub source-refresh and scan schedules from Render.

This script never sends mail. It only dispatches the repository's existing
workflow_dispatch entry points after a short grace period if the matching
GitHub schedule event is absent or failed. The scan workflow's durable UTC-hour
claim remains the final duplicate guard.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import os
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen


OWNER = "emirhankaya985-cloud"
REPOSITORY = "musteri-avcisi-ai"
BRANCH = "main"
API_ROOT = f"https://api.github.com/repos/{OWNER}/{REPOSITORY}"
SOURCE_WORKFLOW = "osm-incremental-discovery.yml"
SCAN_WORKFLOW = "lead-digest.yml"
GMAIL_WORKFLOW = "gmail-delivery-watch.yml"
NATIONAL_WORKFLOW = "national-district-scan.yml"
SOURCE_HOUR_UTC = 9  # 12:05 Istanbul
SCAN_HOURS_UTC = range(24)  # hourly, around the clock
GRACE_MINUTES = 12
    # The single hourly watchdog check runs after this grace period and before
    # the following scan slot.
RETRY_MINUTES = (12, 25, 40)
GMAIL_WATCHDOG_MINUTE_UTC = 40
TIMEOUT_SECONDS = 15


def _slot_bounds(slot_start: datetime, slot_end: datetime | None = None):
    return slot_start, slot_end or slot_start + timedelta(hours=1)


def _expected_slots(now: datetime) -> list[tuple[str, datetime]]:
    """Return only schedule slots whose short grace period has elapsed."""
    if now.tzinfo is None:
        raise ValueError("timezone-aware time required")
    now = now.astimezone(timezone.utc)
    slots: list[tuple[str, datetime]] = []

    source_slot = now.replace(hour=SOURCE_HOUR_UTC, minute=5, second=0,
                              microsecond=0)
    source_check = source_slot + timedelta(minutes=GRACE_MINUTES)
    if (now.hour == SOURCE_HOUR_UTC
            and now.minute in RETRY_MINUTES):
        slots.append((SOURCE_WORKFLOW, source_slot))

    if now.hour in SCAN_HOURS_UTC and now.minute in RETRY_MINUTES:
        scan_slot = now.replace(minute=13, second=0, microsecond=0)
        if now >= scan_slot + timedelta(minutes=GRACE_MINUTES):
            slots.append((SCAN_WORKFLOW, scan_slot))
    # Actions can start late. Recover only this hour's Gmail slot, never a
    # stale hour after rollover. Do not broaden the national scan window.
    if now.minute >= GMAIL_WATCHDOG_MINUTE_UTC:
        slots.append((GMAIL_WORKFLOW, now.replace(minute=7, second=0, microsecond=0)))
    if now.hour == 1 and now.minute == 40:
        slots.append((NATIONAL_WORKFLOW, now.replace(minute=0, second=0, microsecond=0)))
    return slots


def _matching_runs(payload: dict, slot_start: datetime,
                   slot_end: datetime | None = None) -> list[dict]:
    runs = payload.get("workflow_runs", [])
    if not isinstance(runs, list):
        raise RuntimeError("GitHub workflow run response was malformed")
    start, end = _slot_bounds(slot_start, slot_end)
    matches = []
    for run in runs:
        if not isinstance(run, dict):
            continue
        if run.get("head_branch") != BRANCH:
            continue
        if run.get("event") not in ("schedule", "workflow_dispatch"):
            continue
        created = run.get("created_at")
        if not isinstance(created, str):
            continue
        try:
            created_at = datetime.fromisoformat(created.replace("Z", "+00:00"))
        except ValueError:
            continue
        if created_at.tzinfo is None:
            continue
        created_at = created_at.astimezone(timezone.utc)
        if start <= created_at < end:
            matches.append(run)
    return matches


def fallback_needed(runs: list[dict]) -> bool:
    """Retry a missed/failed native schedule once, never repeat a dispatch."""
    if any(run.get("event") == "workflow_dispatch" for run in runs):
        return False
    if not runs:
        return True
    # A still-running native job is already doing the work.
    if any(run.get("status") in ("queued", "in_progress", "waiting",
                                 "requested", "pending")
           for run in runs):
        return False
    # Completed successful or intentionally skipped runs count as covered.
    if any(run.get("conclusion") in ("success", "skipped", "neutral")
           for run in runs):
        return False
    return any(run.get("conclusion") in
               ("failure", "cancelled", "timed_out", "action_required")
               for run in runs)


def _request(opener, url: str, token: str, *, data: bytes | None = None):
    headers = {
        "Accept": "application/vnd.github+json",
        "Authorization": f"Bearer {token}",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "musteri-avcisi-render-watchdog/1",
    }
    if data is not None:
        headers["Content-Type"] = "application/json"
    request = Request(url, data=data, headers=headers,
                      method="POST" if data is not None else "GET")
    try:
        return opener(request, timeout=TIMEOUT_SECONDS)
    except HTTPError as exc:
        # Do not print response bodies or authorization headers.
        raise RuntimeError(f"GitHub API HTTP {exc.code}") from None
    except (URLError, TimeoutError, OSError) as exc:
        raise RuntimeError(f"GitHub API network error: {type(exc).__name__}") from None


def _list_runs(opener, workflow: str, slot_start: datetime, token: str,
               slot_end: datetime | None = None) -> list[dict]:
    query = urlencode({
        "branch": BRANCH,
        "per_page": 100,
    })
    url = f"{API_ROOT}/actions/workflows/{workflow}/runs?{query}"
    with _request(opener, url, token) as response:
        payload = json.loads(response.read().decode("utf-8"))
    return _matching_runs(payload, slot_start, slot_end)


def _dispatch(opener, workflow: str, token: str) -> None:
    url = f"{API_ROOT}/actions/workflows/{workflow}/dispatches"
    payload = {"ref": BRANCH}
    if workflow == NATIONAL_WORKFLOW:
        payload["inputs"] = {"shard_index": "auto"}
    body = json.dumps(payload).encode("utf-8")
    with _request(opener, url, token, data=body):
        pass  # A 204 response is the expected acknowledgement.


def run(now=None, *, env=None, opener=urlopen, output=print) -> int:
    env = os.environ if env is None else env
    token = env.get("GITHUB_ACTIONS_DISPATCH_TOKEN", "").strip()
    if not token:
        raise RuntimeError("GITHUB_ACTIONS_DISPATCH_TOKEN is required")
    now = now or datetime.now(timezone.utc)
    due = _expected_slots(now)
    if not due:
        output("RENDER_WATCHDOG: no_due_slots")
        return 0

    for workflow, slot_start in due:
        if workflow == SOURCE_WORKFLOW:
            slot_end = slot_start.replace(hour=14, minute=0, second=0,
                                          microsecond=0)
        elif workflow == NATIONAL_WORKFLOW:
            slot_end = slot_start + timedelta(days=1)
        else:
            slot_end = None
        runs = _list_runs(opener, workflow, slot_start, token, slot_end)
        if fallback_needed(runs):
            _dispatch(opener, workflow, token)
            output(f"RENDER_WATCHDOG: dispatched={workflow}; slot={slot_start:%Y-%m-%dT%H:%MZ}")
        else:
            output(f"RENDER_WATCHDOG: covered={workflow}; slot={slot_start:%Y-%m-%dT%H:%MZ}")
    return 0


if __name__ == "__main__":
    run()
