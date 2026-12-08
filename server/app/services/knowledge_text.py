"""Reading a document's text and splitting it into sections.

Nothing here touches the database, Storage, or the queue, and nothing here logs
document text. Problems with the file itself raise UnreadableDocument, whose
message is safe to show to the people who uploaded it.
"""

import logging
import re
from dataclasses import dataclass, field
from io import BytesIO
from typing import Any

from langchain_text_splitters import MarkdownHeaderTextSplitter, RecursiveCharacterTextSplitter
from pypdf import PdfReader
from pypdf.errors import PyPdfError

CHUNK_SIZE = 1000
CHUNK_OVERLAP = 150
MAX_PDF_PAGES = 2000
MAX_CHUNKS = 10_000

# pypdf writes its own warnings about damaged files, which are noise here.
logging.getLogger("pypdf").setLevel(logging.ERROR)

_SPLITTER = RecursiveCharacterTextSplitter(
    chunk_size=CHUNK_SIZE,
    chunk_overlap=CHUNK_OVERLAP,
    separators=["\n\n", "\n", ". ", " ", ""],
)
_MARKDOWN_HEADINGS = MarkdownHeaderTextSplitter(
    headers_to_split_on=[("#", "h1"), ("##", "h2"), ("###", "h3")],
    strip_headers=False,
)


class UnreadableDocument(Exception):
    """The file cannot be turned into text. Retrying will not help."""


@dataclass(frozen=True)
class Section:
    content: str
    metadata: dict[str, Any] = field(default_factory=dict)


def _clean(text: str) -> str:
    # PostgreSQL text cannot hold NUL characters; PDFs sometimes produce them.
    text = text.replace("\x00", "").replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"[ \t]+\n", "\n", text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def _pdf_pages(data: bytes) -> list[tuple[int, str]]:
    try:
        reader = PdfReader(BytesIO(data))
        if reader.is_encrypted and not reader.decrypt(""):
            raise UnreadableDocument("This PDF is password-protected. Upload a copy without a password.")
        if len(reader.pages) > MAX_PDF_PAGES:
            raise UnreadableDocument(f"This PDF has more than {MAX_PDF_PAGES} pages.")
        return [(number, _clean(page.extract_text() or "")) for number, page in enumerate(reader.pages, start=1)]
    except UnreadableDocument:
        raise
    except (PyPdfError, ValueError, KeyError, TypeError, AttributeError, IndexError, RecursionError):
        raise UnreadableDocument("This PDF couldn't be read. It may be damaged.") from None


def _split(text: str, metadata: dict[str, Any]) -> list[Section]:
    return [Section(piece, dict(metadata)) for piece in _SPLITTER.split_text(text) if piece.strip()]


def split_document(mime_type: str, data: bytes) -> list[Section]:
    """Turn a stored file into ordered sections, with page numbers or headings as metadata."""
    sections: list[Section] = []
    if mime_type == "application/pdf":
        for number, text in _pdf_pages(data):
            if text:
                sections.extend(_split(text, {"page": number}))
        if not sections:
            raise UnreadableDocument("No text could be found in this PDF. It may be a scanned image.")
    else:
        try:
            text = _clean(data.decode("utf-8-sig"))
        except UnicodeDecodeError:
            raise UnreadableDocument("This file is not UTF-8 text.") from None
        if mime_type == "text/markdown":
            for part in _MARKDOWN_HEADINGS.split_text(text):
                headings = [part.metadata[key] for key in ("h1", "h2", "h3") if key in part.metadata]
                sections.extend(_split(part.page_content, {"headings": headings} if headings else {}))
        else:
            sections = _split(text, {})
        if not sections:
            raise UnreadableDocument("The file has no text in it.")

    if len(sections) > MAX_CHUNKS:
        raise UnreadableDocument("This document is too long to prepare. Split it into smaller files.")
    return sections
