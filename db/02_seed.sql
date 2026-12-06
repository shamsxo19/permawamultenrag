
-- 1. Create tenants
INSERT INTO tenants (name)
VALUES
    ('Company A'),
    ('Company B');


-- 2. Create tenant-specific roles
INSERT INTO roles (name, tenant_id)
SELECT 'HR', id FROM tenants WHERE name = 'Company A'
UNION ALL
SELECT 'Finance', id FROM tenants WHERE name = 'Company A'
UNION ALL
SELECT 'Admin', id FROM tenants WHERE name = 'Company A'
UNION ALL
SELECT 'Engineering', id FROM tenants WHERE name = 'Company B'
UNION ALL
SELECT 'HR', id FROM tenants WHERE name = 'Company B'
UNION ALL
SELECT 'Admin', id FROM tenants WHERE name = 'Company B';


-- 3. Create users
-- Password hashes are placeholders for this database exercise.
INSERT INTO users (email, password_hash, tenant_id)
SELECT 'hr@companya.com', 'placeholder', id
FROM tenants WHERE name = 'Company A'
UNION ALL
SELECT 'finance@companya.com', 'placeholder', id
FROM tenants WHERE name = 'Company A'
UNION ALL
SELECT 'hr@companyb.com', 'placeholder', id
FROM tenants WHERE name = 'Company B'
UNION ALL
SELECT 'engineering@companyb.com', 'placeholder', id
FROM tenants WHERE name = 'Company B';


-- 4. Assign roles to users
INSERT INTO user_roles (user_id, role_id, tenant_id)
SELECT u.id, r.id, u.tenant_id
FROM users u
JOIN roles r ON r.tenant_id = u.tenant_id
WHERE
    (u.email = 'hr@companya.com' AND r.name = 'HR')
    OR
    (u.email = 'finance@companya.com' AND r.name = 'Finance')
    OR
    (u.email = 'hr@companyb.com' AND r.name = 'HR')
    OR
    (u.email = 'engineering@companyb.com' AND r.name = 'Engineering');


-- 5. Create documents
INSERT INTO documents (tenant_id, content)
SELECT id, 'Employees receive 20 days of annual leave.'
FROM tenants WHERE name = 'Company A'
UNION ALL
SELECT id, 'The company provides medical insurance.'
FROM tenants WHERE name = 'Company A'
UNION ALL
SELECT id, 'The engineering team uses Python and Java.'
FROM tenants WHERE name = 'Company B';


-- 6. Assign document permissions
INSERT INTO document_roles (document_id, role_id, tenant_id)
SELECT d.id, r.id, d.tenant_id
FROM documents d
JOIN tenants t ON t.id = d.tenant_id
JOIN roles r ON r.tenant_id = d.tenant_id
WHERE
    (t.name = 'Company A'
        AND d.content = 'Employees receive 20 days of annual leave.'
        AND r.name IN ('HR', 'Admin'))
    OR
    (t.name = 'Company A'
        AND d.content = 'The company provides medical insurance.'
        AND r.name IN ('Finance', 'Admin'))
    OR
    (t.name = 'Company B'
        AND d.content = 'The engineering team uses Python and Java.'
        AND r.name IN ('Engineering', 'Admin'));
    