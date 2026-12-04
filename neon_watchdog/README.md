# Free Neon schedule backup

This function backs up the data source and hourly scan schedules for `emirhankaya985-cloud/musteri-avcisi-ai`. It never dispatches `execute-outreach.yml` or sends business mail.

Neon project: `blue-credit-61250659`; branch: `br-crimson-leaf-bh5chn9v`; function slug: `musteriwatchdog`. The deployed schedule trigger `musteri-avcisi-free-watchdog` runs at `25 9-16 * * *` UTC (12:25–19:25 Europe/Istanbul) and is initially disabled until its token is configured.

Setup:
1. Create a fine-grained GitHub personal access token for **only** `musteri-avcisi-ai`, with repository **Actions: Read and write** permission.
2. In Neon Functions for `musteriwatchdog`, add the write-only environment secret `GITHUB_ACTIONS_DISPATCH_TOKEN`. Do not put its value in Git, an issue, or chat.
3. Enable the existing Neon trigger `musteri-avcisi-free-watchdog`.
4. Check the first trigger invocation and corresponding GitHub Actions run. The function only dispatches missing source refresh and scan workflows; the scan's private DB slot claim prevents duplicate hour work.

The function checks Neon's trigger delivery ID, refuses requests outside the Istanbul work window, and fails closed when the token is missing.
