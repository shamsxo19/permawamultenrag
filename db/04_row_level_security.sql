-- Phase 10: Row-Level Security (RLS).
--
-- Run from the project root in PowerShell:
--   cmd /c "docker exec -i permission-rag-db psql -v ON_ERROR_STOP=1 -U rag_user -d permission_rag < db/04_row_level_security.sql"
-- Then give the new login its password with:
--   python -m scripts.setup_app_role
--
-- THREAT MODEL. The app's own queries already filter by tenant and role.
-- RLS is the second wall: if a future query forgets those filters, or a bug
-- passes the wrong document id, Postgres itself still refuses to return rows
-- from another tenant, or documents the user's roles don't allow.
--
-- WHY A NEW LOGIN. rag_user (from docker-compose) is a SUPERUSER and owns the
-- tables. Superusers ALWAYS bypass RLS, and table owners bypass it unless
-- FORCE is set. So the app must connect as a separate, ordinary login:
--   rag_app: not superuser, no BYPASSRLS, owns nothing, only the grants below.
-- rag_user stays as the admin/migration login and is never used by the app.

BEGIN;

-- 1. The restricted application login (password is set by scripts/setup_app_role.py,
--    so no secret lives in this file).
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'rag_app') THEN
        CREATE ROLE rag_app NOLOGIN NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE;
    END IF;
END
$$;

-- 2. Least-privilege grants. Note users: the app may read everything EXCEPT
--    password_hash (a column-level grant). Login will check passwords through
--    a dedicated function later, so a leaky query can never return hashes.
GRANT USAGE ON SCHEMA public TO rag_app;
GRANT SELECT ON tenants TO rag_app;
GRANT SELECT (id, email, tenant_id, created_at) ON users TO rag_app;
GRANT SELECT ON roles, user_roles TO rag_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON documents, document_roles, document_chunks TO rag_app;
GRANT USAGE, SELECT ON SEQUENCE documents_id_seq, document_chunks_id_seq TO rag_app;

-- 3. Who is asking? The backend sets these two values at the start of every
--    transaction, from the verified login, with set_config(..., true)
--    (= SET LOCAL: cleared automatically at COMMIT/ROLLBACK, so a pooled
--    connection can't carry one user's context into the next request).
--    NULLIF turns "not set" into NULL, and NULL never equals anything, so a
--    query with no context sees NOTHING. This is "fail closed".
CREATE OR REPLACE FUNCTION app_current_tenant() RETURNS integer
LANGUAGE sql STABLE SET search_path = public AS $$
    SELECT NULLIF(current_setting('app.current_tenant_id', true), '')::integer
$$;

CREATE OR REPLACE FUNCTION app_current_user() RETURNS integer
LANGUAGE sql STABLE SET search_path = public AS $$
    SELECT NULLIF(current_setting('app.current_user_id', true), '')::integer
$$;

-- True when the current user holds at least one role allowed on the document.
CREATE OR REPLACE FUNCTION app_can_read_document(doc_id integer) RETURNS boolean
LANGUAGE sql STABLE SET search_path = public AS $$
    SELECT EXISTS (
        SELECT 1
        FROM document_roles dr
        JOIN user_roles ur
          ON ur.role_id = dr.role_id
         AND ur.tenant_id = dr.tenant_id
        WHERE dr.document_id = doc_id
          AND ur.user_id = app_current_user()
    )
$$;

-- 4. Turn RLS on. FORCE makes it apply to the table owner too (superusers
--    still bypass, which is exactly why the app doesn't use rag_user).
ALTER TABLE tenants         ENABLE ROW LEVEL SECURITY;
ALTER TABLE users           ENABLE ROW LEVEL SECURITY;
ALTER TABLE roles           ENABLE ROW LEVEL SECURITY;
ALTER TABLE user_roles      ENABLE ROW LEVEL SECURITY;
ALTER TABLE documents       ENABLE ROW LEVEL SECURITY;
ALTER TABLE document_roles  ENABLE ROW LEVEL SECURITY;
ALTER TABLE document_chunks ENABLE ROW LEVEL SECURITY;
ALTER TABLE tenants         FORCE ROW LEVEL SECURITY;
ALTER TABLE users           FORCE ROW LEVEL SECURITY;
ALTER TABLE roles           FORCE ROW LEVEL SECURITY;
ALTER TABLE user_roles      FORCE ROW LEVEL SECURITY;
ALTER TABLE documents       FORCE ROW LEVEL SECURITY;
ALTER TABLE document_roles  FORCE ROW LEVEL SECURITY;
ALTER TABLE document_chunks FORCE ROW LEVEL SECURITY;

-- 5. Wall 1, tenant isolation, on every tenant-scoped table.
--    USING decides which existing rows are visible / updatable / deletable.
--    WITH CHECK decides which new or changed rows may be written, so you
--    can't insert a row into another tenant or move a row there.
DROP POLICY IF EXISTS tenant_isolation ON tenants;
CREATE POLICY tenant_isolation ON tenants FOR SELECT TO rag_app
    USING (id = app_current_tenant());

DROP POLICY IF EXISTS tenant_isolation ON users;
CREATE POLICY tenant_isolation ON users FOR ALL TO rag_app
    USING (tenant_id = app_current_tenant()) WITH CHECK (tenant_id = app_current_tenant());

DROP POLICY IF EXISTS tenant_isolation ON roles;
CREATE POLICY tenant_isolation ON roles FOR ALL TO rag_app
    USING (tenant_id = app_current_tenant()) WITH CHECK (tenant_id = app_current_tenant());

DROP POLICY IF EXISTS tenant_isolation ON user_roles;
CREATE POLICY tenant_isolation ON user_roles FOR ALL TO rag_app
    USING (tenant_id = app_current_tenant()) WITH CHECK (tenant_id = app_current_tenant());

DROP POLICY IF EXISTS tenant_isolation ON documents;
CREATE POLICY tenant_isolation ON documents FOR ALL TO rag_app
    USING (tenant_id = app_current_tenant()) WITH CHECK (tenant_id = app_current_tenant());

DROP POLICY IF EXISTS tenant_isolation ON document_roles;
CREATE POLICY tenant_isolation ON document_roles FOR ALL TO rag_app
    USING (tenant_id = app_current_tenant()) WITH CHECK (tenant_id = app_current_tenant());

DROP POLICY IF EXISTS tenant_isolation ON document_chunks;
CREATE POLICY tenant_isolation ON document_chunks FOR ALL TO rag_app
    USING (tenant_id = app_current_tenant()) WITH CHECK (tenant_id = app_current_tenant());

-- 6. Wall 2, role access, for READING document text. RESTRICTIVE means it is
--    ANDed with the tenant policy: a row must pass both. (Normal "permissive"
--    policies are ORed, which would let either one alone grant access.)
DROP POLICY IF EXISTS role_access ON documents;
CREATE POLICY role_access ON documents AS RESTRICTIVE FOR SELECT TO rag_app
    USING (app_can_read_document(id));

DROP POLICY IF EXISTS role_access ON document_chunks;
CREATE POLICY role_access ON document_chunks AS RESTRICTIVE FOR SELECT TO rag_app
    USING (app_can_read_document(document_id));

COMMIT;
