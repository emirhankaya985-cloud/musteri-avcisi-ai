# Render schedule watchdog

The optional Render Cron job backs up only the two data workflows below. It
does not dispatch the business-mail workflow.

| Purpose | Istanbul time | UTC schedule | Workflow |
| --- | --- | --- | --- |
| Source snapshot refresh | 12:05 daily | 09:05 | `osm-incremental-discovery.yml` |
| Hourly scan | 12:13–16:13 | 09:13–13:13 | `lead-digest.yml` |

The Render job checks at 09:10 and 09:20 UTC each hour from 09:00 through
13:00. It dispatches a `workflow_dispatch` only when the matching native
scheduled run is absent or failed after its grace period. An in-progress or
successful run is treated as covered. The scan's existing PostgreSQL UTC-hour
claim is the final duplicate guard. The source workflow also checks its durable
snapshot date and checksum before importing; a repeat that is no longer due is
a no-op.

## Render service settings

- Type: Cron Job
- Repository: `emirhankaya985-cloud/musteri-avcisi-ai`
- Branch: `main`
- Runtime: Python
- Build command: `python --version`
- Start command: `python tools/render_schedule_watchdog.py`
- Schedule: `10,20 9-13 * * *` (UTC)
- Plan: smallest available CPU plan
- Secret environment variable: `GITHUB_ACTIONS_DISPATCH_TOKEN`

Create a fine-grained GitHub token restricted to this repository with Actions
write access. Add its value directly to the Render Cron service's secret
environment variables. Never put it in a repository file, Action log, or chat.
The watchdog requires this token and fails closed if it is missing.

This is a backup trigger, not a promise that GitHub, Render, or the OSM source
will always be available. It cannot repair a failure that occurs after a scan
already claims its UTC-hour slot. It intentionally never dispatches
`execute-outreach.yml`; that workflow remains governed by the existing private
recipient-eligibility, sender-reputation, suppression, and quota checks.
