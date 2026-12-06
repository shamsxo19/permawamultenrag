-- Phase 11: login support.
--
-- Run from the project root in PowerShell:
--   cmd /c "docker exec -i permission-rag-db psql -v ON_ERROR_STOP=1 -U rag_user -d permission_rag < db/05_auth.sql"

BEGIN;

-- 1. A short, URL-safe tenant identifier used at login ("company-a").
--    Emails are unique per tenant, not globally (the same person could work
--    for two customers), so login needs tenant + email.
ALTER TABLE tenants ADD COLUMN IF NOT EXISTS slug VARCHAR(50);
UPDATE tenants SET slug = 'company-a' WHERE name = 'Company A' AND slug IS NULL;
UPDATE tenants SET slug = 'company-b' WHERE name = 'Company B' AND slug IS NULL;
ALTER TABLE tenants ALTER COLUMN slug SET NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS tenants_slug_key ON tenants (slug);

-- 2. The login chicken-and-egg problem: RLS hides users until we know the
--    tenant and user, but we only learn those by looking the user up.
--    Answer: one narrow SECURITY DEFINER function. It runs with its owner's
--    rights (rag_user, which bypasses RLS) but can only do this single lookup.
--    rag_app may call it; it may still not SELECT password_hash directly.
--    SET search_path stops anyone from planting a fake "users" table in
--    another schema to hijack the function (a classic definer-function attack).
CREATE OR REPLACE FUNCTION auth_lookup_user(p_tenant_slug text, p_email text)
RETURNS TABLE (user_id integer, tenant_id integer, password_hash text)
LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
    SELECT u.id, u.tenant_id, u.password_hash
    FROM users u
    JOIN tenants t ON t.id = u.tenant_id
    WHERE t.slug = p_tenant_slug
      AND lower(u.email) = lower(p_email)
$$;

REVOKE ALL ON FUNCTION auth_lookup_user(text, text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION auth_lookup_user(text, text) TO rag_app;

COMMIT;
