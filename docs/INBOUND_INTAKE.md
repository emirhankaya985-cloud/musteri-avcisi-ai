# Inbound request intake (disabled by default)

Separate from cold outreach. Visitors request information about a selected service.
Only email, service, request ID, notice version and timestamp are stored. No
marketing opt-in, SMTP, analytics, third-party scripts or automatic CRM eligibility.
A submitted address does not establish ownership. Review genuine requests before
responding solely to the specific request; do not add them to marketing lists.
Do not publish or accept real data until the applicable privacy notice (including
controller identity/contact), retention period, deletion process, lawful basis and
required disclosures have been reviewed. Owner identity is not hardcoded.

Deployment preparation (not performed): isolated HTTPS service using
gunicorn and psycopg[binary], entry point leadhunter.inbound_intake:application.
Apply migrations/inbound_request_intake.sql and create a separate restricted
database login; verify it cannot read CRM or credentials. Set private environment
variables INBOUND_DATABASE_URL, INBOUND_PUBLIC_ORIGIN (exact https origin),
INBOUND_PRIVACY_NOTICE, INBOUND_NOTICE_VERSION and only then INBOUND_ENABLED=true.
No public deployment or paid service is authorized by this draft.
Set infrastructure rate limiting and access-log privacy, abuse monitoring,
retention cleanup and restricted owner review before public launch.
Form enforces request size, origin, honeypot and 100 total / 3 per email requests
per rolling day. These are not comprehensive bot protection.
Run python -m unittest discover -s tests -p test_inbound_intake.py.
Existing SMTP and eligibility gates remain unchanged.
