"""Check GitHub's hourly receipts before dispatching owner workflows.

This is intended for a single Render cron at minute 45 UTC. It never handles
customer data and never runs the workflows locally. The scan workflow must
also enforce its own atomic per-hour claim before this dispatcher is enabled.
"""

import json
import os
from datetime import datetime, timezone
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


REPOSITORY = "emirhankaya985-cloud/musteri-avcisi-ai"
API = f"https://api.github.com/repos/{REPOSITORY}/actions/workflows"
WORKFLOWS = ("lead-digest.yml", "gmail-delivery-watch.yml")


def request_json(url, token, *, payload=None):
    headers = {
        "Accept": "application/vnd.github+json",
        "Authorization": f"Bearer {token}",
        "User-Agent": "musteri-avcisi-schedule-dispatch",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = Request(url, data=data, headers=headers,
                  method="POST" if data is not None else "GET")
    with urlopen(req, timeout=20) as response:
        if data is not None:
            if response.status != 204:
                raise RuntimeError("GitHub did not accept the workflow dispatch")
            return None
        return json.load(response)


def current_hour_has_run(result, now):
    if not isinstance(result, dict) or not isinstance(result.get("workflow_runs"), list):
        raise RuntimeError("GitHub workflow history unavailable")
    hour = now.replace(minute=0, second=0, microsecond=0)
    for item in result["workflow_runs"]:
        if item.get("head_branch") != "main":
            continue
        stamp = item.get("created_at")
        if not isinstance(stamp, str):
            raise RuntimeError("GitHub workflow history has no timestamp")
        created = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
        if created.tzinfo is None:
            raise RuntimeError("GitHub workflow timestamp has no timezone")
        if created.astimezone(timezone.utc) >= hour:
            return True
    return False


def run(now=None, *, env=None, get=request_json, output=print):
    env = os.environ if env is None else env
    token = env.get("GITHUB_ACTIONS_DISPATCH_TOKEN", "")
    if not token:
        raise RuntimeError("Repository-scoped GitHub Actions token is missing")
    if now is not None and now.tzinfo is None:
        raise RuntimeError("Dispatcher clock must include a timezone")
    now = datetime.now(timezone.utc) if now is None else now.astimezone(timezone.utc)
    if not 45 <= now.minute <= 59:
        raise RuntimeError("Dispatcher must run only in the late UTC hour")
    for workflow in WORKFLOWS:
        url = f"{API}/{workflow}"
        history = get(f"{url}/runs?branch=main&per_page=30", token)
        if current_hour_has_run(history, now):
            output(f"{workflow}: existing run in current UTC hour")
            continue
        payload = {"ref": "main"}
        if workflow == "lead-digest.yml":
            # The workflow must require this input and fail closed to no mail.
            payload["inputs"] = {"outreach_enabled": "false"}
        get(f"{url}/dispatches", token, payload=payload)
        output(f"{workflow}: dispatch accepted")


if __name__ == "__main__":
    try:
        run()
    except (HTTPError, URLError, ValueError) as exc:
        raise SystemExit(f"Schedule dispatch failed closed: {type(exc).__name__}") from None
