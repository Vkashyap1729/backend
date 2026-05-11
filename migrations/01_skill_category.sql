CREATE EXTENSION IF NOT EXISTS pg_trgm;
CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE IF NOT EXISTS skill_category (
    id          uuid         DEFAULT gen_random_uuid() PRIMARY KEY,
    name        varchar(100) NOT NULL,
    description varchar(500),
    created_by  varchar(255) NOT NULL DEFAULT 'system',
    updated_by  varchar(255),
    created_at  timestamp    NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at  timestamp             DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uk_skill_category_name UNIQUE (name)
);

CREATE INDEX IF NOT EXISTS idx_skill_category_name
    ON skill_category USING btree (name);
