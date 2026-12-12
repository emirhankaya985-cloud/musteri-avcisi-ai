-- Apply only after privacy review, with a dedicated non-owner application role.
-- No modification of the existing CRM or email send controls.
CREATE SCHEMA IF NOT EXISTS inbound;
CREATE TABLE IF NOT EXISTS inbound.requests (
    request_id uuid PRIMARY KEY,
    email text NOT NULL CHECK (length(email) BETWEEN 3 AND 254),
    service text NOT NULL CHECK (service IN ('website','automation','whatsapp')),
    notice_version text NOT NULL CHECK (length(notice_version) BETWEEN 1 AND 100),
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS inbound_requests_created_idx ON inbound.requests(created_at);
CREATE INDEX IF NOT EXISTS inbound_requests_email_created_idx ON inbound.requests(email,created_at);
REVOKE ALL ON SCHEMA inbound FROM PUBLIC;
REVOKE ALL ON inbound.requests FROM PUBLIC;
-- Provision a separate least-privilege login outside this file.
-- Grant schema USAGE and table SELECT/INSERT only to that role.
-- Configure retention/deletion and verify no access to existing CRM before launch.
