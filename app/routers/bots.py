from fastapi import APIRouter, Depends, UploadFile, File, HTTPException
from fastapi.responses import JSONResponse
from sqlalchemy.ext.asyncio import AsyncSession
import traceback

from app.database import get_db
from app.schemas.bot import BotCreate, BotUpdate, BotResponse, KnowledgeBaseUpload, DocumentUploadResponse, DocumentInfo, RAGConfigUpdate
from app.services.bot_service import create_bot, get_user_bots, get_bot, update_bot, delete_bot, update_knowledge_base, delete_knowledge_entry
from app.services.rag_service import index_document, list_documents, delete_document, check_knowledge_limit
from app.middleware.auth import get_current_user
from app.models.user import User
from app.config import get_settings

settings = get_settings()
router = APIRouter(prefix="/api/bots", tags=["Bots"])


@router.post("/", response_model=BotResponse)
async def create(
    data: BotCreate,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    try:
        bot = await create_bot(db, user.id, data)
        return BotResponse.model_validate(bot)
    except HTTPException:
        raise
    except Exception as e:
        print(f"BOT CREATE ERROR: {e}\n{traceback.format_exc()}")
        return JSONResponse(status_code=500, content={"detail": str(e)})


@router.get("/", response_model=list[BotResponse])
async def list_bots(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    bots = await get_user_bots(db, user.id)
    return [BotResponse.model_validate(b) for b in bots]


@router.get("/{bot_id}", response_model=BotResponse)
async def get(
    bot_id: str,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    bot = await get_bot(db, bot_id, user.id)
    return BotResponse.model_validate(bot)


@router.put("/{bot_id}", response_model=BotResponse)
async def update(
    bot_id: str,
    data: BotUpdate,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    try:
        bot = await update_bot(db, bot_id, user.id, data)
        return BotResponse.model_validate(bot)
    except HTTPException:
        raise
    except Exception as e:
        print(f"[BOT UPDATE ERROR] {type(e).__name__}: {e}")
        raise HTTPException(status_code=500, detail=f"Failed to update bot: {str(e)}")


@router.delete("/{bot_id}")
async def delete(
    bot_id: str,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await delete_bot(db, bot_id, user.id)
    return {"detail": "Bot deleted"}


@router.post("/{bot_id}/knowledge", response_model=BotResponse)
async def upload_knowledge(
    bot_id: str,
    data: KnowledgeBaseUpload,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    bot = await update_knowledge_base(db, bot_id, user.id, data.texts, append=True)
    return BotResponse.model_validate(bot)


@router.post("/{bot_id}/knowledge/upload", response_model=BotResponse)
async def upload_knowledge_file(
    bot_id: str,
    file: UploadFile = File(...),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    if file.content_type not in ("text/plain", "text/csv", "text/markdown"):
        raise HTTPException(status_code=400, detail="Only .txt, .csv, and .md files are supported")
    content = await file.read()
    text = content.decode("utf-8", errors="ignore").strip()
    if not text:
        raise HTTPException(status_code=400, detail="File is empty")
    # Split into chunks by double newline or keep as single entry if small
    chunks = [c.strip() for c in text.split("\n\n") if c.strip()]
    bot = await update_knowledge_base(db, bot_id, user.id, chunks, append=True)
    return BotResponse.model_validate(bot)


@router.delete("/{bot_id}/knowledge/{entry_index}", response_model=BotResponse)
async def remove_knowledge_entry(
    bot_id: str,
    entry_index: int,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    bot = await delete_knowledge_entry(db, bot_id, user.id, entry_index)
    return BotResponse.model_validate(bot)


@router.post("/{bot_id}/documents", response_model=DocumentUploadResponse)
async def upload_document(
    bot_id: str,
    file: UploadFile = File(...),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Upload a document (text, PDF) for RAG indexing."""
    await get_bot(db, bot_id, user.id)

    allowed_types = ["text/plain", "text/csv", "text/markdown", "application/pdf"]
    if file.content_type not in allowed_types:
        raise HTTPException(400, f"File type not supported. Allowed: txt, csv, md, pdf")

    content = await file.read()
    if len(content) > settings.max_document_size_mb * 1024 * 1024:
        raise HTTPException(400, f"File too large. Max size: {settings.max_document_size_mb}MB")

    result = await index_document(db, bot_id, content, file.filename or "document", file.content_type or "text/plain", user_id=user.id)
    return DocumentUploadResponse(**result.__dict__)


@router.get("/{bot_id}/documents", response_model=list[DocumentInfo])
async def get_documents(
    bot_id: str,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """List all indexed documents for a bot."""
    await get_bot(db, bot_id, user.id)
    docs = await list_documents(db, bot_id)
    return [DocumentInfo(**d) for d in docs]


@router.delete("/{bot_id}/documents/{document_id}")
async def remove_document(
    bot_id: str,
    document_id: str,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Delete a document and all its chunks."""
    await get_bot(db, bot_id, user.id)
    deleted = await delete_document(db, bot_id, document_id)
    if deleted == 0:
        raise HTTPException(404, "Document not found")
    return {"detail": "Document deleted", "chunks_removed": deleted}


@router.put("/{bot_id}/rag-config", response_model=BotResponse)
async def update_rag_config(
    bot_id: str,
    config: RAGConfigUpdate,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Update RAG configuration for a bot."""
    bot = await get_bot(db, bot_id, user.id)
    current_config = bot.rag_config or {"enabled": True, "top_k": 5, "similarity_threshold": 0.7}
    update_data = config.model_dump(exclude_unset=True)
    current_config.update(update_data)
    bot.rag_config = current_config
    await db.flush()
    return BotResponse.model_validate(bot)


# --- Website Scraper ---
from pydantic import BaseModel as PydanticBaseModel


class ScrapeRequest(PydanticBaseModel):
    url: str
    max_pages: int = 10


@router.post("/{bot_id}/scrape-url")
async def scrape_website_for_kb(
    bot_id: str,
    data: ScrapeRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Scrape a website URL and auto-index the content as knowledge chunks."""
    bot = await get_bot(db, bot_id, user.id)
    max_pages = min(data.max_pages, 20)  # Cap at 20 pages

    # Validate URL
    from urllib.parse import urlparse
    parsed = urlparse(data.url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise HTTPException(400, "Invalid URL. Must start with http:// or https://")

    from app.services.scraper_service import scrape_website
    try:
        pages = await scrape_website(data.url, max_pages=max_pages)
    except Exception as e:
        raise HTTPException(400, f"Scraping failed: {str(e)}")
    
    if not pages:
        raise HTTPException(400, "Could not extract any content from the URL (pages had less than 20 words)")

    # Index each page as a document
    indexed = 0
    total_chunks = 0
    for page in pages:
        if not page["text"] or page["word_count"] < 20:
            continue
        content = f"# {page['title']}\nSource: {page['url']}\n\n{page['text']}"
        content_bytes = content.encode("utf-8")
        doc_name = f"{page['title'][:60]} ({page['url']})"
        try:
            result = await index_document(db, bot_id, content_bytes, doc_name, "text/plain", user_id=user.id)
            indexed += 1
            total_chunks += result.chunk_count
        except HTTPException:
            # Re-raise limit errors to stop scraping
            raise
        except Exception as e:
            print(f"[SCRAPER] Failed to index {page['url']}: {e}")

    return {
        "status": "success",
        "pages_scraped": len(pages),
        "pages_indexed": indexed,
        "total_chunks": total_chunks,
        "pages": [{"url": p["url"], "title": p["title"], "words": p["word_count"]} for p in pages],
    }
