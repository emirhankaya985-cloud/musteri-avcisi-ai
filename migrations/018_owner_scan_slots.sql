-- One private claim per UTC hour, acquired before any source or customer work.
-- No customer data or credentials are stored here.
CREATE TABLE IF NOT EXISTS owner_scan_slots (
    slot_hour timestamptz PRIMARY KEY,
    scan_run_id text NOT NULL UNIQUE CHECK (scan_run_id ~ '^[0-9]{6,24}$'),
    claimed_at timestamptz NOT NULL DEFAULT now()
);
REVOKE ALL ON owner_scan_slots FROM PUBLIC;
