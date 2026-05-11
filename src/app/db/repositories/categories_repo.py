"""Category repository.

Schema (from existing.txt):
  skill_category(id uuid pk, name varchar(100) unique NOT NULL,
                 description varchar(500), created_by varchar(255) NOT NULL,
                 updated_by varchar(255), created_at timestamp, updated_at timestamp)
"""

import asyncpg

from app.schemas.taxonomy import Category

_CREATED_BY = "system"


async def list_categories(pool: asyncpg.Pool, name: str | None = None) -> list[Category]:
    if name:
        rows = await pool.fetch(
            "SELECT id, name, description FROM skill_category "
            "WHERE name ILIKE $1 ORDER BY name",
            f"%{name}%",
        )
    else:
        rows = await pool.fetch("SELECT id, name, description FROM skill_category ORDER BY name")
    return [Category(id=r["id"], name=r["name"], description=r["description"]) for r in rows]


async def create_category(pool: asyncpg.Pool, name: str, description: str | None) -> Category:
    row = await pool.fetchrow(
        """
        INSERT INTO skill_category (name, description, created_by)
        VALUES ($1, $2, $3)
        RETURNING id, name, description
        """,
        name,
        description,
        _CREATED_BY,
    )
    return Category(id=row["id"], name=row["name"], description=row["description"])
