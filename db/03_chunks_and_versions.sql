-- Phase 9: chunks and document versioning.
-- Additive only: existing tables and rows are kept.
--
-- Run from the project root in PowerShell:
--   cmd /c "docker exec -i permission-rag-db psql -v ON_ERROR_STOP=1 -U rag_user -d permission_rag < db/03_chunks_and_versions.sql"

BEGIN;

-- 1. Extra document metadata.
--    current_version says which chunks are "live". Updating a document writes
--    new chunks with version + 1 and bumps current_version in one transaction,
--    so searches switch to the new text at the same instant.
ALTER TABLE documents ADD COLUMN IF NOT EXISTS title TEXT;
ALTER TABLE documents ADD COLUMN IF NOT EXISTS current_version INTEGER NOT NULL DEFAULT 1;
ALTER TABLE documents ADD COLUMN IF NOT EXISTS updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP;
ALTER TABLE documents ADD COLUMN IF NOT EXISTS source VARCHAR(20) NOT NULL DEFAULT 'seed';

UPDATE documents SET title = 'Annual leave policy'  WHERE title IS NULL AND content = 'Employees receive 20 days of annual leave.';
UPDATE documents SET title = 'Medical insurance'    WHERE title IS NULL AND content = 'The company provides medical insurance.';
UPDATE documents SET title = 'Engineering handbook' WHERE title IS NULL AND content = 'The engineering team uses Python and Java.';

-- 2. Chunks: one row per piece of a document, each with its own embedding.
--    Chunks have no permissions of their own. They inherit the parent
--    document's permissions, checked at query time through document_roles,
--    so revoking a role hides every chunk of that document immediately.
--    The composite foreign key stops a chunk from claiming a different tenant
--    than its document.
CREATE TABLE IF NOT EXISTS document_chunks (
    id SERIAL PRIMARY KEY,
    document_id INTEGER NOT NULL,
    tenant_id INTEGER NOT NULL,
    version INTEGER NOT NULL,
    chunk_index INTEGER NOT NULL,
    content TEXT NOT NULL,
    embedding vector(384),
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,

    UNIQUE (document_id, version, chunk_index),

    FOREIGN KEY (document_id, tenant_id)
        REFERENCES documents(id, tenant_id)
        ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS document_chunks_doc_version_idx ON document_chunks (document_id, version);
CREATE INDEX IF NOT EXISTS document_chunks_tenant_idx ON document_chunks (tenant_id);
CREATE INDEX IF NOT EXISTS document_roles_role_idx ON document_roles (role_id);
CREATE INDEX IF NOT EXISTS user_roles_role_idx ON user_roles (role_id);

COMMIT;
