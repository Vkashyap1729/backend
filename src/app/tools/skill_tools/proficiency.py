from uuid import UUID

from app.db.pool import get_pool
from app.db.repositories import proficiency_repo


async def get_proficiency_levels(skill_id: UUID) -> list[dict]:
    pool = get_pool()
    levels = await proficiency_repo.list_proficiency_levels(pool, skill_id=skill_id)
    return [lv.model_dump(mode="json") for lv in levels]


async def create_proficiency_level(
    skill_id: UUID,
    level: str,
    definitions: str,
    examples: list[str] | None = None,
) -> dict:
    pool = get_pool()
    prof = await proficiency_repo.create_proficiency_level(
        pool, skill_id=skill_id, level=level, definitions=definitions, examples=examples
    )
    return prof.model_dump(mode="json")


async def update_proficiency_level(
    proficiency_id: int,
    level: str | None = None,
    definitions: str | None = None,
    examples: list[str] | None = None,
) -> dict:
    pool = get_pool()
    prof = await proficiency_repo.update_proficiency_level(
        pool,
        proficiency_id=proficiency_id,
        level=level,
        definitions=definitions,
        examples=examples,
    )
    return prof.model_dump(mode="json")
