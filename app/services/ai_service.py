import os
import logging
from openai import AsyncOpenAI
from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession
from app.config import get_settings

logger = logging.getLogger(__name__)
settings = get_settings()
_client = None


def get_openai_client() -> AsyncOpenAI:
    global _client
    if _client is None:
        api_key = settings.openai_api_key or os.environ.get("OPENAI_API_KEY", "")
        if not api_key:
            raise HTTPException(status_code=503, detail="OpenAI API key not configured")
        _client = AsyncOpenAI(api_key=api_key)
    return _client


async def generate_response(
    messages: list[dict],
    system_prompt: str,
    model: str = "gpt-4o-mini",
    temperature: float = 0.7,
    max_tokens: int = 1000,
    knowledge_context: str | None = None,
) -> tuple[str, int]:
    """Generate AI response. Returns (response_text, tokens_used)."""

    system_content = system_prompt
    if knowledge_context:
        system_content += f"\n\n--- KNOWLEDGE BASE ---\nUse the following information to answer questions:\n{knowledge_context}\n--- END KNOWLEDGE BASE ---"

    full_messages = [{"role": "system", "content": system_content}] + messages

    client = get_openai_client()
    response = await client.chat.completions.create(
        model=model,
        messages=full_messages,
        temperature=temperature,
        max_tokens=max_tokens,
    )

    reply = response.choices[0].message.content or ""
    tokens = response.usage.total_tokens if response.usage else 0

    return reply, tokens


def search_knowledge_base_keyword(knowledge_base: dict | None, query: str) -> str | None:
    """Simple keyword search over knowledge base chunks (fallback)."""
    if not knowledge_base or "texts" not in knowledge_base:
        return None

    query_words = set(query.lower().split())
    scored = []

    for text in knowledge_base["texts"]:
        text_words = set(text.lower().split())
        overlap = len(query_words & text_words)
        if overlap > 0:
            scored.append((overlap, text))

    scored.sort(reverse=True, key=lambda x: x[0])
    top = scored[:3]

    if not top:
        return None

    return "\n\n".join(t[1] for t in top)


async def search_knowledge_base(
    knowledge_base: dict | None,
    query: str,
    bot_id: str | None = None,
    db: AsyncSession | None = None,
) -> str | None:
    """Semantic search over knowledge base with keyword fallback."""
    if db and bot_id:
        try:
            from app.services.rag_service import semantic_search, keyword_search_chunks
            results = await semantic_search(db, bot_id, query)
            if results:
                return "\n\n".join(r.content for r in results)
            # Fallback to keyword search on chunks if semantic search found nothing
            keyword_results = await keyword_search_chunks(db, bot_id, query)
            if keyword_results:
                return "\n\n".join(r.content for r in keyword_results)
        except Exception as e:
            logger.warning(f"Vector search failed, falling back to keyword: {e}")

    return search_knowledge_base_keyword(knowledge_base, query)
