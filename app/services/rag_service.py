import uuid
import logging
from dataclasses import dataclass
from sqlalchemy import select, delete, func
from sqlalchemy.ext.asyncio import AsyncSession
from fastapi import HTTPException

from app.models.knowledge import KnowledgeChunk
from app.models.bot import Bot
from app.models.subscription import Subscription
from app.services.embedding_service import generate_embedding, generate_embeddings_batch
from app.services.chunking_service import chunk_document, Chunk
from app.config import get_settings

logger = logging.getLogger(__name__)
settings = get_settings()


async def get_user_total_chunks(db: AsyncSession, user_id: str) -> int:
    """Get total knowledge chunks across all bots for a user."""
    result = await db.execute(
        select(func.count(KnowledgeChunk.id))
        .join(Bot, KnowledgeChunk.bot_id == Bot.id)
        .where(Bot.owner_id == user_id)
    )
    return result.scalar() or 0


async def check_knowledge_limit(db: AsyncSession, user_id: str, new_chunks: int = 0) -> dict:
    """
    Check if user can add more knowledge chunks.
    Returns dict with current usage and limit info.
    Raises HTTPException if limit would be exceeded.
    """
    # Get subscription
    sub_result = await db.execute(select(Subscription).where(Subscription.user_id == user_id))
    subscription = sub_result.scalar_one_or_none()
    
    chunks_limit = subscription.knowledge_chunks_limit if subscription else 100
    chunks_used = await get_user_total_chunks(db, user_id)
    
    if chunks_used + new_chunks > chunks_limit:
        raise HTTPException(
            status_code=403,
            detail=f"Knowledge base limit reached ({chunks_used}/{chunks_limit} chunks). "
                   f"Cannot add {new_chunks} more chunks. Upgrade your plan for more storage."
        )
    
    return {
        "chunks_used": chunks_used,
        "chunks_limit": chunks_limit,
        "chunks_available": chunks_limit - chunks_used,
    }


@dataclass
class RetrievalResult:
    content: str
    score: float
    document_name: str | None
    chunk_index: int


@dataclass
class DocumentIndexResult:
    document_id: str
    document_name: str
    document_type: str
    chunk_count: int
    status: str
    error: str | None = None


def cosine_similarity(a: list[float], b: list[float]) -> float:
    dot_product = sum(x * y for x, y in zip(a, b))
    norm_a = sum(x * x for x in a) ** 0.5
    norm_b = sum(x * x for x in b) ** 0.5
    if norm_a == 0 or norm_b == 0:
        return 0.0
    return dot_product / (norm_a * norm_b)


async def semantic_search(
    db: AsyncSession,
    bot_id: str,
    query: str,
    top_k: int | None = None,
    similarity_threshold: float | None = None,
) -> list[RetrievalResult]:
    top_k = top_k or settings.max_chunks_per_query
    similarity_threshold = similarity_threshold or settings.similarity_threshold

    result = await db.execute(
        select(KnowledgeChunk)
        .where(KnowledgeChunk.bot_id == bot_id)
        .where(KnowledgeChunk.embedding_json.isnot(None))
    )
    chunks = result.scalars().all()

    if not chunks:
        return []

    query_embedding = await generate_embedding(query)

    scored = []
    for chunk in chunks:
        if chunk.embedding_json:
            score = cosine_similarity(query_embedding, chunk.embedding_json)
            if score >= similarity_threshold:
                scored.append((score, chunk))

    scored.sort(reverse=True, key=lambda x: x[0])
    top_results = scored[:top_k]

    return [
        RetrievalResult(
            content=chunk.content,
            score=score,
            document_name=chunk.document_name,
            chunk_index=chunk.chunk_index,
        )
        for score, chunk in top_results
    ]


async def keyword_search_chunks(
    db: AsyncSession,
    bot_id: str,
    query: str,
    top_k: int = 3,
) -> list[RetrievalResult]:
    """Keyword-based search over knowledge chunks as fallback."""
    result = await db.execute(
        select(KnowledgeChunk)
        .where(KnowledgeChunk.bot_id == bot_id)
    )
    chunks = result.scalars().all()

    if not chunks:
        return []

    query_words = set(query.lower().split())
    scored = []

    for chunk in chunks:
        content_lower = chunk.content.lower()
        # Count keyword matches
        matches = sum(1 for word in query_words if word in content_lower)
        if matches > 0:
            scored.append((matches, chunk))

    scored.sort(reverse=True, key=lambda x: x[0])
    top_results = scored[:top_k]

    return [
        RetrievalResult(
            content=chunk.content,
            score=float(match_count),
            document_name=chunk.document_name,
            chunk_index=chunk.chunk_index,
        )
        for match_count, chunk in top_results
    ]

async def index_document(
    db: AsyncSession,
    bot_id: str,
    content: bytes,
    filename: str,
    content_type: str,
    user_id: str | None = None,
) -> DocumentIndexResult:
    document_id = str(uuid.uuid4())

    doc_type_map = {
        "application/pdf": "pdf",
        "text/plain": "text",
        "text/csv": "csv",
        "text/markdown": "markdown",
    }
    document_type = doc_type_map.get(content_type, "text")

    try:
        chunks = await chunk_document(content, filename, content_type)
        if not chunks:
            return DocumentIndexResult(
                document_id=document_id,
                document_name=filename,
                document_type=document_type,
                chunk_count=0,
                status="failed",
                error="No content could be extracted",
            )

        # Check knowledge limit before processing (if user_id provided)
        if user_id:
            await check_knowledge_limit(db, user_id, new_chunks=len(chunks))

        texts = [c.content for c in chunks]
        embeddings = await generate_embeddings_batch(texts)

        for chunk, embedding in zip(chunks, embeddings):
            db_chunk = KnowledgeChunk(
                bot_id=bot_id,
                document_id=document_id,
                document_name=filename,
                document_type=document_type,
                content=chunk.content,
                chunk_index=chunk.index,
                token_count=chunk.token_count,
                embedding_json=embedding,
            )
            db.add(db_chunk)

        await db.flush()

        return DocumentIndexResult(
            document_id=document_id,
            document_name=filename,
            document_type=document_type,
            chunk_count=len(chunks),
            status="indexed",
        )

    except Exception as e:
        logger.error(f"Failed to index document {filename}: {e}")
        return DocumentIndexResult(
            document_id=document_id,
            document_name=filename,
            document_type=document_type,
            chunk_count=0,
            status="failed",
            error=str(e),
        )


async def delete_document(db: AsyncSession, bot_id: str, document_id: str) -> int:
    result = await db.execute(
        delete(KnowledgeChunk)
        .where(KnowledgeChunk.bot_id == bot_id)
        .where(KnowledgeChunk.document_id == document_id)
    )
    await db.flush()
    return result.rowcount


async def list_documents(db: AsyncSession, bot_id: str) -> list[dict]:
    result = await db.execute(
        select(
            KnowledgeChunk.document_id,
            KnowledgeChunk.document_name,
            KnowledgeChunk.document_type,
            func.count(KnowledgeChunk.id).label("chunk_count"),
            func.min(KnowledgeChunk.created_at).label("created_at"),
        )
        .where(KnowledgeChunk.bot_id == bot_id)
        .where(KnowledgeChunk.document_id.isnot(None))
        .group_by(
            KnowledgeChunk.document_id,
            KnowledgeChunk.document_name,
            KnowledgeChunk.document_type,
        )
    )
    return [
        {
            "document_id": row.document_id,
            "document_name": row.document_name,
            "document_type": row.document_type,
            "chunk_count": row.chunk_count,
            "created_at": row.created_at,
        }
        for row in result
    ]


async def index_text(
    db: AsyncSession,
    bot_id: str,
    text: str,
    document_name: str | None = None,
) -> DocumentIndexResult:
    return await index_document(
        db=db,
        bot_id=bot_id,
        content=text.encode("utf-8"),
        filename=document_name or "text_input",
        content_type="text/plain",
    )
