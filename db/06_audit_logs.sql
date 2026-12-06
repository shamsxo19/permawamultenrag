-- Phase 12/13: audit logging.
--
-- Run from the project root in PowerShell:
--   cmd /c "docker exec -i permission-rag-db psql -v ON_ERROR_STOP=1 -U rag_user -d permission_rag < db/06_audit_logs.sql"
--
-- Answers "who retrieved what, when, and was it allowed?" without copying
-- sensitive text into the log: questions are stored as a SHA-256 hash plus
-- length (enough to spot repeats and probing), and retrieved content is
-- recorded only as document/chunk ids.

BEGIN;

CREATE TABLE IF NOT EXISTS audit_logs (
    id BIGSERIAL PRIMARY KEY,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    request_id UUID NOT NULL,
    tenant_id INTEGER REFERENCES tenants(id),   -- NULL only for logins to an unknown tenant
    user_id INTEGER,                            -- NULL when the login email didn't match
    action VARCHAR(30) NOT NULL,                -- login, search, ask, document_view, document_create
    outcome VARCHAR(20) NOT NULL,               -- allowed, denied, not_found, failed, no_results
    query_sha256 CHAR(64),
    query_length INTEGER,
    document_ids INTEGER[] NOT NULL DEFAULT '{}',
    chunk_ids INTEGER[] NOT NULL DEFAULT '{}',
    metadata JSONB NOT NULL DEFAULT '{}'
);

CREATE INDEX IF NOT EXISTS audit_logs_tenant_time_idx ON audit_logs (tenant_id, created_at DESC);
CREATE INDEX IF NOT EXISTS audit_logs_user_time_idx ON audit_logs (user_id, created_at DESC);

-- Append-only for the app: it may INSERT and (Admins only) SELECT, never
-- UPDATE or DELETE. Someone who compromises the app can't erase their tracks.
GRANT SELECT, INSERT ON audit_logs TO rag_app;
GRANT USAGE ON SEQUENCE audit_logs_id_seq TO rag_app;

ALTER TABLE audit_logs ENABLE ROW LEVEL SECURITY;
ALTER TABLE audit_logs FORCE ROW LEVEL SECURITY;

-- Writes: only into your own tenant, only as yourself.
DROP POLICY IF EXISTS audit_insert ON audit_logs;
CREATE POLICY audit_insert ON audit_logs FOR INSERT TO rag_app
    WITH CHECK (tenant_id = app_current_tenant() AND user_id = app_current_user());

-- Reads: only your tenant's log, and only if you hold the Admin role.
DROP POLICY IF EXISTS audit_admin_read ON audit_logs;
CREATE POLICY audit_admin_read ON audit_logs FOR SELECT TO rag_app
    USING (
        tenant_id = app_current_tenant()
        AND EXISTS (
            SELECT 1 FROM user_roles ur JOIN roles r ON r.id = ur.role_id
            WHERE ur.user_id = app_current_user() AND r.name = 'Admin'
        )
    );

-- Login attempts happen before there is a user context, so they are written
-- by a narrow SECURITY DEFINER function that resolves the tenant itself.
CREATE OR REPLACE FUNCTION audit_record_login(p_request_id uuid, p_tenant_slug text, p_user_id integer, p_success boolean)
RETURNS void
LANGUAGE sql SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
    INSERT INTO audit_logs (request_id, tenant_id, user_id, action, outcome, metadata)
    SELECT p_request_id,
           (SELECT id FROM tenants WHERE slug = p_tenant_slug),
           p_user_id,
           'login',
           CASE WHEN p_success THEN 'allowed' ELSE 'failed' END,
           jsonb_build_object('tenant_slug', left(p_tenant_slug, 50))
$$;

REVOKE ALL ON FUNCTION audit_record_login(uuid, text, integer, boolean) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION audit_record_login(uuid, text, integer, boolean) TO rag_app;

COMMIT;
