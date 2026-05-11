from uuid import UUID

from app.db.pool import get_pool
from app.db.repositories import categories_repo


async def get_categories(name: str | None = None) -> list[dict]:
    pool = get_pool()
    cats = await categories_repo.list_categories(pool, name=name)
    return [c.model_dump(mode="json") for c in cats]


async def create_category(name: str, description: str | None = None) -> dict:
    pool = get_pool()
    cat = await categories_repo.create_category(pool, name=name, description=description)
    return cat.model_dump(mode="json")
