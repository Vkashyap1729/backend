CREATE TABLE IF NOT EXISTS skill_proficiency_level (
    id                  bigserial    PRIMARY KEY,
    skill_id            uuid         NOT NULL REFERENCES skill_taxonomy(id),
    level               varchar(255) NOT NULL,
    definitions         text         NOT NULL,
    examples            jsonb,
    version             int4         NOT NULL DEFAULT 1,
    is_latest           bool         NOT NULL DEFAULT true,
    created_at          timestamp             DEFAULT CURRENT_TIMESTAMP,
    created_by          varchar(255) NOT NULL DEFAULT 'system',
    updated_at          timestamp             DEFAULT CURRENT_TIMESTAMP,
    updated_by          varchar(255),
    previous_version_id bigint                REFERENCES skill_proficiency_level(id) ON DELETE RESTRICT,
    embedding           vector(1536),
    search_text         tsvector     GENERATED ALWAYS AS (
                            to_tsvector('english', level || ' ' || definitions)
                        ) STORED
);

-- Partial unique index: allows row-per-version
CREATE UNIQUE INDEX IF NOT EXISTS uk_skill_proficiency_level_skill_latest
    ON skill_proficiency_level (level, skill_id)
    WHERE is_latest;

CREATE INDEX IF NOT EXISTS idx_skill_proficiency_level_level
    ON skill_proficiency_level USING btree (level);

CREATE INDEX IF NOT EXISTS idx_skill_proficiency_level_skill_id
    ON skill_proficiency_level USING btree (skill_id);

-- Full-text search
CREATE INDEX IF NOT EXISTS idx_skill_proficiency_search
    ON skill_proficiency_level USING gin (search_text)
    WHERE is_latest;

-- Semantic vector search (HNSW)
CREATE INDEX IF NOT EXISTS idx_skill_proficiency_embedding
    ON skill_proficiency_level USING hnsw (embedding vector_cosine_ops)
    WHERE is_latest;
