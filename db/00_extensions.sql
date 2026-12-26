-- Runs first (files in db/ are applied in name order on a fresh database).
-- pgvector ships in the pgvector/pgvector image but still has to be enabled
-- per database before any vector(...) column can be created.
CREATE EXTENSION IF NOT EXISTS vector;
