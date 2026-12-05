import re
from dataclasses import dataclass
from pypdf import PdfReader
from io import BytesIO
from app.services.embedding_service import count_tokens
from app.config import get_settings

settings = get_settings()


@dataclass
class Chunk:
    content: str
    index: int
    token_count: int


def split_into_sentences(text: str) -> list[str]:
    pattern = r'(?<=[.!?])\s+'
    sentences = re.split(pattern, text)
    return [s.strip() for s in sentences if s.strip()]


def chunk_text(
    text: str,
    chunk_size: int | None = None,
    chunk_overlap: int | None = None,
) -> list[Chunk]:
    chunk_size = chunk_size or settings.default_chunk_size
    chunk_overlap = chunk_overlap or settings.default_chunk_overlap

    sentences = split_into_sentences(text)
    if not sentences:
        return []

    chunks = []
    current_sentences = []
    current_tokens = 0

    for sentence in sentences:
        sentence_tokens = count_tokens(sentence)

        if current_tokens + sentence_tokens > chunk_size and current_sentences:
            chunk_text = " ".join(current_sentences)
            chunks.append(Chunk(
                content=chunk_text,
                index=len(chunks),
                token_count=current_tokens,
            ))

            overlap_sentences = []
            overlap_tokens = 0
            for s in reversed(current_sentences):
                s_tokens = count_tokens(s)
                if overlap_tokens + s_tokens <= chunk_overlap:
                    overlap_sentences.insert(0, s)
                    overlap_tokens += s_tokens
                else:
                    break

            current_sentences = overlap_sentences
            current_tokens = overlap_tokens

        current_sentences.append(sentence)
        current_tokens += sentence_tokens

    if current_sentences:
        chunk_text = " ".join(current_sentences)
        chunks.append(Chunk(
            content=chunk_text,
            index=len(chunks),
            token_count=count_tokens(chunk_text),
        ))

    return chunks


def extract_pdf_text(content: bytes) -> str:
    reader = PdfReader(BytesIO(content))
    text_parts = []
    for page in reader.pages:
        page_text = page.extract_text()
        if page_text:
            text_parts.append(page_text)
    return "\n\n".join(text_parts)


async def chunk_document(content: bytes, filename: str, content_type: str) -> list[Chunk]:
    if content_type == "application/pdf":
        text = extract_pdf_text(content)
    else:
        text = content.decode("utf-8", errors="ignore")

    return chunk_text(text)
