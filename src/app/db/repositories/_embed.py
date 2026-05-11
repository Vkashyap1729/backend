"""Embedding helper shared by all write repositories.

If the embedding call fails (rate limit, network), returns None.
The caller stores NULL and a reconciliation job can re-embed later.
"""

from typing import Optional

from app.logging import get_logger

log = get_logger(__name__)


async def embed_text_safe(text: str) -> Optional[str]:
    """Returns the embedding as pgvector text format '[x, y, ...]' or None on failure.

    asyncpg has no pgvector codec — callers must pass a string so Postgres can
    cast it via $n::vector.  str(list) produces '[x, y, z]' which is exactly
    what pgvector's input function expects.

    Uses aembed_documents (async-native) instead of the deprecated
    loop.run_in_executor pattern with embed_documents.
    """
    try:
        from app.models.embedding_registry import get_embeddings

        embeddings = get_embeddings()
        vecs = await embeddings.aembed_documents([text])
        return str(vecs[0])
    except Exception as exc:
        log.warning("embedding_failed", text_preview=text[:50], error=str(exc))
        return None
