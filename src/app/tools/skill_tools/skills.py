from uuid import UUID

from app.db.pool import get_pool
from app.db.repositories import skills_repo


async def get_skills(
    category_id: UUID | None = None,
    status: str | None = None,
) -> list[dict]:
    pool = get_pool()
    skills = await skills_repo.list_skills(pool, category_id=category_id, status=status)
    return [s.model_dump(mode="json") for s in skills]


async def create_skill(
    name: str,
    description: str,
    category_id: UUID,
    status: str = "ACTIVE",
) -> dict:
    pool = get_pool()
    skill = await skills_repo.create_skill(
        pool, name=name, description=description, category_id=category_id, status=status
    )
    return skill.model_dump(mode="json")


async def update_skill(
    skill_id: UUID,
    name: str | None = None,
    description: str | None = None,
) -> dict:
    pool = get_pool()
    skill = await skills_repo.update_skill(
        pool, skill_id=skill_id, name=name, description=description
    )
    return skill.model_dump(mode="json")


async def change_skill_status(skill_id: UUID, status: str) -> dict:
    pool = get_pool()
    skill = await skills_repo.change_skill_status(pool, skill_id=skill_id, status=status)
    return skill.model_dump(mode="json")
