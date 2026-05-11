"""Hybrid search repository: pg_trgm (fuzzy) + pgvector (semantic) → RRF fusion.

Targets v1 test schema (migration 0002) where embedding is an inline column on
skill_taxonomy — no JOIN to a separate embedding table needed.

RRF constant k=60 is a well-understood baseline (Robertson 2009).
"""

from uuid import UUID

import asyncpg

from app.schemas.taxonomy import Skill


async def search_skills_hybrid(
    pool: asyncpg.Pool,
    query: str,
    query_vector: list[float],
    k: int = 20,
    category_id: UUID | None = None,
    status: str | None = None,
) -> list[tuple[Skill, float]]:
    """Returns (skill, rrf_score) sorted descending."""
    # Build optional filter clauses and params positionally.
    # asyncpg has no pgvector codec — pass the vector as its text representation
    # so Postgres casts it via $2::vector.  str([...]) produces '[x, y, z]' which
    # is exactly what pgvector's input function expects.
    params: list = [query, str(query_vector)]
    cat_filter = ""
    status_filter = ""

    if category_id is not None:
        params.append(category_id)
        cat_filter = f"AND category_id = ${len(params)}"
    if status is not None:
        params.append(status)
        status_filter = f"AND status = ${len(params)}"

    rows = await pool.fetch(
        f"""
        WITH trgm AS (
            SELECT id,
                   similarity(name, $1) AS score,
                   ROW_NUMBER() OVER (ORDER BY similarity(name, $1) DESC) AS rn
            FROM skill_taxonomy
            WHERE is_latest = TRUE
              AND name % $1
              {cat_filter}
              {status_filter}
            ORDER BY score DESC
            LIMIT 50
        ),
        vec AS (
            SELECT id,
                   1 - (embedding <=> $2::vector) AS score,
                   ROW_NUMBER() OVER (ORDER BY embedding <=> $2::vector) AS rn
            FROM skill_taxonomy
            WHERE is_latest = TRUE
              AND embedding IS NOT NULL
              {cat_filter}
              {status_filter}
            ORDER BY embedding <=> $2::vector
            LIMIT 50
        ),
        rrf AS (
            SELECT id, SUM(1.0 / (60 + rn)) AS rrf_score
            FROM (
                SELECT id, rn FROM trgm
                UNION ALL
                SELECT id, rn FROM vec
            ) combined
            GROUP BY id
        )
        SELECT st.id, st.name, st.description, st.category_id, st.status,
               st.version, st.is_latest, rrf.rrf_score
        FROM rrf
        JOIN skill_taxonomy st ON st.id = rrf.id
        ORDER BY rrf.rrf_score DESC
        LIMIT {k}
        """,
        *params,
    )

    return [(_row_to_skill(r), float(r["rrf_score"])) for r in rows]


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
