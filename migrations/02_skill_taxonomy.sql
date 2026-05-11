CREATE TABLE IF NOT EXISTS skill_taxonomy (
    id                  uuid         DEFAULT gen_random_uuid() PRIMARY KEY,
    name                varchar(100) NOT NULL,
    description         text         NOT NULL,
    category_id         uuid         NOT NULL REFERENCES skill_category(id),
    previous_version_id uuid                  REFERENCES skill_taxonomy(id) ON DELETE RESTRICT,
    is_latest           bool         NOT NULL DEFAULT true,
    version             int4         NOT NULL DEFAULT 1,
    status              varchar(20)  NOT NULL DEFAULT 'ACTIVE',
    created_by          varchar(255) NOT NULL DEFAULT 'system',
    updated_by          varchar(255),
    created_at          timestamp             DEFAULT CURRENT_TIMESTAMP,
    updated_at          timestamp             DEFAULT CURRENT_TIMESTAMP,
    embedding           vector(1536),
    search_text         tsvector     GENERATED ALWAYS AS (
                            to_tsvector('english', name || ' ' || description)
                        ) STORED
);

-- Partial unique index: allows row-per-version (old rows have is_latest=false)
CREATE UNIQUE INDEX IF NOT EXISTS uk_skill_taxonomy_name_cat_latest
    ON skill_taxonomy (name, category_id)
    WHERE is_latest;

CREATE INDEX IF NOT EXISTS idx_skill_taxonomy_name
    ON skill_taxonomy USING btree (name);

CREATE INDEX IF NOT EXISTS idx_skill_taxonomy_status
    ON skill_taxonomy USING btree (status);

-- Fuzzy name search (pg_trgm)
CREATE INDEX IF NOT EXISTS idx_skill_taxonomy_name_trgm
    ON skill_taxonomy USING gin (name gin_trgm_ops)
    WHERE is_latest;

-- Full-text search
CREATE INDEX IF NOT EXISTS idx_skill_taxonomy_search
    ON skill_taxonomy USING gin (search_text)
    WHERE is_latest;

-- Semantic vector search (HNSW)
CREATE INDEX IF NOT EXISTS idx_skill_taxonomy_embedding
    ON skill_taxonomy USING hnsw (embedding vector_cosine_ops)
    WHERE is_latest;
