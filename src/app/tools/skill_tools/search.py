"""NLP retrieval tools.

search_skills: hybrid pg_trgm + pgvector over skill_taxonomy, fused via RRF.
extract_skills_from_text: LLM phrase extraction → search_skills per phrase → dedupe.
"""

import asyncio
from uuid import UUID

from app.db.pool import get_pool
from app.db.repositories import search_repo
from app.db.repositories._embed import embed_text_safe
from app.logging import get_logger

log = get_logger(__name__)


async def search_skills(
    query: str,
    k: int = 20,
    category_id: UUID | None = None,
    status: str | None = None,
) -> list[dict]:
    pool = get_pool()
    query_vector = await embed_text_safe(query)

    if query_vector is None:
        log.warning("search_skills: no embedding vector generated", query=query)
        return []

    results = await search_repo.search_skills_hybrid(
        pool,
        query=query,
        query_vector=query_vector,
        k=k,
        category_id=category_id,
        status=status,
    )
    return [
        {**skill.model_dump(mode="json"), "score": round(score, 4)}
        for skill, score in results
    ]


async def extract_skills_from_text(text: str, k_per_phrase: int = 5) -> dict:
    """Extract candidate skill phrases from free text then search each."""
    phrases = await _extract_phrases(text)
    tasks = [search_skills(phrase, k=k_per_phrase) for phrase in phrases]
    per_phrase = await asyncio.gather(*tasks, return_exceptions=True)

    seen_ids: set[str] = set()
    grouped: list[dict] = []

    for phrase, results in zip(phrases, per_phrase):
        if isinstance(results, Exception):
            log.warning("phrase_search_failed", phrase=phrase, error=str(results))
            continue
        matches = []
        for r in results:
            sid = str(r["id"])
            if sid not in seen_ids:
                seen_ids.add(sid)
                matches.append(r)
        if matches:
            grouped.append({"phrase": phrase, "matches": matches})

    return {"phrases": phrases, "results": grouped}


async def _extract_phrases(text: str) -> list[str]:
    from langchain_core.messages import HumanMessage, SystemMessage

    from app.models.llm_registry import get_llm

    llm = get_llm("skill_agent")
    response = await llm.ainvoke(
        [
            SystemMessage(
                content=(
                    "Extract skill names and technical competencies from the text below. "
                    "Return ONLY a comma-separated list of short phrases (2-4 words each). "
                    "No explanations, no bullet points — just the comma-separated list."
                )
            ),
            HumanMessage(content=text[:4000]),
        ]
    )
    raw = response.content if isinstance(response.content, str) else ""
    return [p.strip() for p in raw.split(",") if p.strip()]
