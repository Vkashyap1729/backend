from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.checkpoint.postgres import checkpointer_lifespan
from app.db.pool import close_pool, create_pool
from app.logging import configure_logging, get_logger
from app.models.embedding_registry import init_embedding_registry
from app.models.llm_registry import init_llm_registry
from app.settings import settings
from app.tools.registry import init_tool_registry

log = get_logger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    configure_logging(settings.log_level)
    log.info("starting up")

    init_llm_registry(settings.agents_config_path)
    init_embedding_registry(settings.agents_config_path)
    init_tool_registry(settings.tools_config_path)

    await create_pool(settings.database_url)
    log.info("db pool ready")

    async with checkpointer_lifespan(settings.database_url) as checkpointer:
        log.info("checkpointer ready")

        from app.agents.graph import build_graph

        app.state.graph = build_graph(checkpointer)
        log.info("graph compiled")

        yield

    await close_pool()
    log.info("shutdown complete")


def create_app() -> FastAPI:
    app = FastAPI(title="Deccan AI Backend", lifespan=lifespan)

    from app.api.routes.chat import router as chat_router
    from app.api.routes.health import router as health_router
    from app.api.routes.resume import router as resume_router

    app.include_router(health_router)
    app.include_router(chat_router)
    app.include_router(resume_router)

    return app


app = create_app()
