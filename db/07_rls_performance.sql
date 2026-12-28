-- Phase 14: make Row-Level Security cheap. Same rules, evaluated once per query.
--
-- New databases get this automatically (docker compose runs db/*.sql in order).
-- On an existing database, run from the project root in PowerShell:
--   cmd /c "docker exec -i permission-rag-db psql -v ON_ERROR_STOP=1 -U rag_user -d permission_rag < db/07_rls_performance.sql"
--
-- THE PROBLEM (found with EXPLAIN ANALYZE). The policies in 04 call functions
-- per row: app_can_read_document(id) ran once for EVERY document and EVERY
-- chunk a query touched, about 0.1 ms each, and app_current_tenant() ran per
-- row too. Functions with a SET clause are never inlined by the planner, so
-- each call is a real function call with its own subquery. At ~1,200 chunks
-- RLS was most of a 35 ms search.
--
-- THE FIX. Wrap the context lookups in (SELECT ...). Postgres then runs them
-- ONCE per query as an "InitPlan" and reuses the value. The role check becomes
-- `id IN (SELECT ... the user's readable document ids ...)`, which Postgres
-- builds once as a hash table and probes per row instead of re-running a
-- subquery per row.
--
-- The rules themselves are unchanged: same tenant check, same role check
-- (the subquery reads document_roles and user_roles under their own RLS, just
-- as app_can_read_document did), same fail-closed behaviour (no context ->
-- NULL -> no rows). scripts/verify_rls.py and the test suite prove it.

BEGIN;

-- Wall 1, tenant isolation: the tenant id is looked up once per query.
DROP POLICY IF EXISTS tenant_isolation ON tenants;
CREATE POLICY tenant_isolation ON tenants FOR SELECT TO rag_app
    USING (id = (SELECT app_current_tenant()));

DROP POLICY IF EXISTS tenant_isolation ON users;
CREATE POLICY tenant_isolation ON users FOR ALL TO rag_app
    USING (tenant_id = (SELECT app_current_tenant()))
    WITH CHECK (tenant_id = (SELECT app_current_tenant()));

DROP POLICY IF EXISTS tenant_isolation ON roles;
CREATE POLICY tenant_isolation ON roles FOR ALL TO rag_app
    USING (tenant_id = (SELECT app_current_tenant()))
    WITH CHECK (tenant_id = (SELECT app_current_tenant()));

DROP POLICY IF EXISTS tenant_isolation ON user_roles;
CREATE POLICY tenant_isolation ON user_roles FOR ALL TO rag_app
    USING (tenant_id = (SELECT app_current_tenant()))
    WITH CHECK (tenant_id = (SELECT app_current_tenant()));

DROP POLICY IF EXISTS tenant_isolation ON documents;
CREATE POLICY tenant_isolation ON documents FOR ALL TO rag_app
    USING (tenant_id = (SELECT app_current_tenant()))
    WITH CHECK (tenant_id = (SELECT app_current_tenant()));

DROP POLICY IF EXISTS tenant_isolation ON document_roles;
CREATE POLICY tenant_isolation ON document_roles FOR ALL TO rag_app
    USING (tenant_id = (SELECT app_current_tenant()))
    WITH CHECK (tenant_id = (SELECT app_current_tenant()));

DROP POLICY IF EXISTS tenant_isolation ON document_chunks;
CREATE POLICY tenant_isolation ON document_chunks FOR ALL TO rag_app
    USING (tenant_id = (SELECT app_current_tenant()))
    WITH CHECK (tenant_id = (SELECT app_current_tenant()));

-- Wall 2, role access (still RESTRICTIVE, so ANDed with the tenant policy):
-- the user's readable document ids are computed once per query.
DROP POLICY IF EXISTS role_access ON documents;
CREATE POLICY role_access ON documents AS RESTRICTIVE FOR SELECT TO rag_app
    USING (id IN (
        SELECT dr.document_id
        FROM document_roles dr
        JOIN user_roles ur ON ur.role_id = dr.role_id AND ur.tenant_id = dr.tenant_id
        WHERE ur.user_id = (SELECT app_current_user())
    ));

DROP POLICY IF EXISTS role_access ON document_chunks;
CREATE POLICY role_access ON document_chunks AS RESTRICTIVE FOR SELECT TO rag_app
    USING (document_id IN (
        SELECT dr.document_id
        FROM document_roles dr
        JOIN user_roles ur ON ur.role_id = dr.role_id AND ur.tenant_id = dr.tenant_id
        WHERE ur.user_id = (SELECT app_current_user())
    ));

-- Audit log policies get the same treatment.
DROP POLICY IF EXISTS audit_insert ON audit_logs;
CREATE POLICY audit_insert ON audit_logs FOR INSERT TO rag_app
    WITH CHECK (tenant_id = (SELECT app_current_tenant()) AND user_id = (SELECT app_current_user()));

DROP POLICY IF EXISTS audit_admin_read ON audit_logs;
CREATE POLICY audit_admin_read ON audit_logs FOR SELECT TO rag_app
    USING (
        tenant_id = (SELECT app_current_tenant())
        AND EXISTS (
            SELECT 1 FROM user_roles ur JOIN roles r ON r.id = ur.role_id
            WHERE ur.user_id = (SELECT app_current_user()) AND r.name = 'Admin'
        )
    );

COMMIT;
