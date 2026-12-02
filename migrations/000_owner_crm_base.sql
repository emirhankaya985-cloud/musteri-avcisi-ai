-- Foundational private CRM schema for a fresh Müşteri Avcısı database.
-- Subsequent numbered migrations add operational evidence and views.
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname='control_center_musteri_reader') THEN
        EXECUTE 'CREATE ROLE control_center_musteri_reader NOLOGIN';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname='cc985_clients_ro') THEN
        EXECUTE 'CREATE ROLE cc985_clients_ro NOLOGIN';
    END IF;
END
$$;

CREATE TABLE IF NOT EXISTS public.owner_leads (
    osm_id text PRIMARY KEY,
    lead_data jsonb NOT NULL CHECK (jsonb_typeof(lead_data) = 'object'),
    status text NOT NULL DEFAULT 'review'
        CHECK (status IN ('review','deferred','email_pending','rejected','email_sent')),
    telegram_message_id bigint,
    first_seen_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    last_presented_at timestamptz,
    approved_at timestamptz,
    sent_at timestamptz,
    CONSTRAINT owner_leads_osm_id_check CHECK (
        osm_id ~ '^(node|way|relation)/[0-9]+$'
        OR osm_id ~ '^website/[a-f0-9]{24}$'
    )
);
CREATE INDEX IF NOT EXISTS owner_leads_status_first_seen_idx
    ON public.owner_leads(status, first_seen_at DESC);
