from contextlib import asynccontextmanager
from typing import AsyncIterator

from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver


def _to_psycopg_url(url: str) -> str:
    return (
        url.replace("postgresql+asyncpg://", "postgresql://")
        .replace("postgresql+psycopg://", "postgresql://")
    )


@asynccontextmanager
async def checkpointer_lifespan(connection_string: str) -> AsyncIterator[AsyncPostgresSaver]:
    """Async context manager that owns the checkpointer lifecycle.

    AsyncPostgresSaver.from_conn_string() is an async context manager — it opens
    a psycopg connection pool on enter and closes it on exit.
    Call setup() once to create the LangGraph checkpoint tables if they don't exist.
    """
    pg_url = _to_psycopg_url(connection_string)
    async with AsyncPostgresSaver.from_conn_string(pg_url) as checkpointer:
        await checkpointer.setup()
        yield checkpointer
