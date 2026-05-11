"""Proficiency level repository — targets the v1 test schema (migration 0002).

Schema (skill_proficiency_level):
  id bigserial, skill_id uuid FK, level varchar(255), definitions text,
  examples jsonb, version int4, is_latest bool,
  created_at timestamp, created_by varchar(255) NOT NULL,
  updated_at timestamp, updated_by varchar(255),
  previous_version_id bigint self-FK,
  embedding vector(1536),
  search_text tsvector GENERATED

update_proficiency_level uses row-per-version (same pattern as skills).
"""

import json
from uuid import UUID

import asyncpg

from app.db.repositories._embed import embed_text_safe
from app.schemas.taxonomy import ProficiencyLevel

_COLS = "id, skill_id, level, definitions, examples, version, is_latest"
_CREATED_BY = "system"


async def list_proficiency_levels(pool: asyncpg.Pool, skill_id: UUID) -> list[ProficiencyLevel]:
    rows = await pool.fetch(
        f"SELECT {_COLS} FROM skill_proficiency_level "
        "WHERE skill_id = $1 AND is_latest = TRUE ORDER BY level",
        skill_id,
    )
    return [_row_to_prof(r) for r in rows]


async def create_proficiency_level(
    pool: asyncpg.Pool,
    skill_id: UUID,
    level: str,
    definitions: str,
    examples: list | None = None,
) -> ProficiencyLevel:
    embedding = await embed_text_safe(f"{level} {definitions}")
    examples_json = json.dumps(examples) if examples else None

    row = await pool.fetchrow(
        f"""
        INSERT INTO skill_proficiency_level
            (skill_id, level, definitions, examples, version, is_latest, created_by, embedding)
        VALUES ($1, $2, $3, $4, 1, TRUE, $5, $6)
        RETURNING {_COLS}
        """,
        skill_id, level, definitions, examples_json, _CREATED_BY, embedding,
    )
    return _row_to_prof(row)


async def update_proficiency_level(
    pool: asyncpg.Pool,
    proficiency_id: int,
    level: str | None = None,
    definitions: str | None = None,
    examples: list | None = None,
) -> ProficiencyLevel:
    """Row-per-version: marks old row is_latest=FALSE, inserts new row."""
    old = await pool.fetchrow(
        f"SELECT {_COLS}, skill_id FROM skill_proficiency_level "
        "WHERE id = $1 AND is_latest = TRUE",
        proficiency_id,
    )
    if old is None:
        raise ValueError(f"Proficiency level {proficiency_id} not found or not latest")

    new_level = level or old["level"]
    new_defs = definitions if definitions is not None else old["definitions"]
    old_ex = old["examples"]
    if isinstance(old_ex, str):
        old_ex = json.loads(old_ex)
    new_ex = examples if examples is not None else old_ex
    embedding = await embed_text_safe(f"{new_level} {new_defs}")

    async with pool.acquire() as conn:
        async with conn.transaction():
            await conn.execute(
                "UPDATE skill_proficiency_level SET is_latest = FALSE, updated_at = NOW() "
                "WHERE id = $1",
                proficiency_id,
            )
            new_row = await conn.fetchrow(
                f"""
                INSERT INTO skill_proficiency_level
                    (skill_id, level, definitions, examples, version, is_latest,
                     previous_version_id, created_by, embedding)
                VALUES ($1, $2, $3, $4, $5, TRUE, $6, $7, $8)
                RETURNING {_COLS}
                """,
                old["skill_id"], new_level, new_defs,
                json.dumps(new_ex) if new_ex else None,
                old["version"] + 1, proficiency_id, _CREATED_BY, embedding,
            )

    return _row_to_prof(new_row)


def _row_to_prof(row) -> ProficiencyLevel:
    examples = row["examples"]
    if isinstance(examples, str):
        examples = json.loads(examples)
    return ProficiencyLevel(
        id=row["id"],
        skill_id=row["skill_id"],
        level=row["level"],
        definitions=row["definitions"],
        examples=examples,
        version=row["version"],
        is_latest=row["is_latest"],
    )
