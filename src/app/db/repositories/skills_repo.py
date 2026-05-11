"""Skill repository — targets the v1 test schema (migration 0002).

Schema (skill_taxonomy):
  id uuid, name varchar(100), description text, category_id uuid FK,
  previous_version_id uuid self-FK, is_latest bool, version int4, status varchar(20),
  created_by varchar(255) NOT NULL, updated_by varchar(255),
  created_at timestamp, updated_at timestamp,
  embedding vector(1536),
  search_text tsvector GENERATED

update_skill uses proper row-per-version (marks old is_latest=FALSE, inserts new row
with previous_version_id). This works because migration 0002 replaced the full unique
constraint with a partial index WHERE is_latest.
"""

from uuid import UUID

import asyncpg

from app.db.repositories._embed import embed_text_safe
from app.schemas.taxonomy import Skill

_COLS = "id, name, description, category_id, status, version, is_latest"
_CREATED_BY = "system"


async def list_skills(
    pool: asyncpg.Pool,
    category_id: UUID | None = None,
    status: str | None = None,
) -> list[Skill]:
    conditions = ["is_latest = TRUE"]
    params: list = []

    if category_id is not None:
        params.append(category_id)
        conditions.append(f"category_id = ${len(params)}")
    if status is not None:
        params.append(status)
        conditions.append(f"status = ${len(params)}")

    where = " AND ".join(conditions)
    rows = await pool.fetch(
        f"SELECT {_COLS} FROM skill_taxonomy WHERE {where} ORDER BY name",
        *params,
    )
    return [_row_to_skill(r) for r in rows]


async def get_skill_by_id(pool: asyncpg.Pool, skill_id: UUID) -> Skill | None:
    row = await pool.fetchrow(
        f"SELECT {_COLS} FROM skill_taxonomy WHERE id = $1",
        skill_id,
    )
    return _row_to_skill(row) if row else None


async def create_skill(
    pool: asyncpg.Pool,
    name: str,
    description: str,
    category_id: UUID,
    status: str = "ACTIVE",
) -> Skill:
    embedding = await embed_text_safe(f"{name} {description}")

    row = await pool.fetchrow(
        f"""
        INSERT INTO skill_taxonomy
            (name, description, category_id, status, is_latest, version, created_by, embedding)
        VALUES ($1, $2, $3, $4, TRUE, 1, $5, $6)
        RETURNING {_COLS}
        """,
        name, description, category_id, status, _CREATED_BY, embedding,
    )
    return _row_to_skill(row)


async def update_skill(
    pool: asyncpg.Pool,
    skill_id: UUID,
    name: str | None = None,
    description: str | None = None,
) -> Skill:
    """Row-per-version: marks old row is_latest=FALSE, inserts new row."""
    old = await pool.fetchrow(
        f"SELECT {_COLS}, category_id FROM skill_taxonomy WHERE id = $1 AND is_latest = TRUE",
        skill_id,
    )
    if old is None:
        raise ValueError(f"Skill {skill_id} not found or not latest version")

    new_name = name or old["name"]
    new_desc = description if description is not None else old["description"]
    embedding = await embed_text_safe(f"{new_name} {new_desc}")

    async with pool.acquire() as conn:
        async with conn.transaction():
            await conn.execute(
                "UPDATE skill_taxonomy SET is_latest = FALSE, updated_at = NOW() WHERE id = $1",
                skill_id,
            )
            new_row = await conn.fetchrow(
                f"""
                INSERT INTO skill_taxonomy
                    (name, description, category_id, status, is_latest, version,
                     previous_version_id, created_by, embedding)
                VALUES ($1, $2, $3, $4, TRUE, $5, $6, $7, $8)
                RETURNING {_COLS}
                """,
                new_name, new_desc, old["category_id"], old["status"],
                old["version"] + 1, skill_id, _CREATED_BY, embedding,
            )

    return _row_to_skill(new_row)


async def change_skill_status(pool: asyncpg.Pool, skill_id: UUID, status: str) -> Skill:
    row = await pool.fetchrow(
        f"""
        UPDATE skill_taxonomy
        SET status = $1, updated_at = NOW(), updated_by = $2
        WHERE id = $3 AND is_latest = TRUE
        RETURNING {_COLS}
        """,
        status, _CREATED_BY, skill_id,
    )
    if row is None:
        raise ValueError(f"Skill {skill_id} not found or not latest version")
    return _row_to_skill(row)


def _row_to_skill(row) -> Skill:
    return Skill(
        id=row["id"],
        name=row["name"],
        description=row["description"],
        category_id=row["category_id"],
        status=row["status"],
        version=row["version"],
        is_latest=row["is_latest"],
    )
