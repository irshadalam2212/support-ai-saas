"""Reading and checking an uploaded knowledge base file before anything is stored."""

import hashlib
import re
from dataclasses import dataclass
from pathlib import PurePosixPath

from fastapi import HTTPException, Request, status
from starlette.datastructures import UploadFile

from app.models.knowledge import MAX_SOURCE_BYTES, SOURCE_VISIBILITIES

MIME_BY_EXTENSION = {".pdf": "application/pdf", ".txt": "text/plain", ".md": "text/markdown"}
ACCEPTED_LABEL = "PDF, TXT, or Markdown"
# Room for the multipart boundaries and the title field around the file itself.
MAX_REQUEST_BYTES = MAX_SOURCE_BYTES + 64 * 1024
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")


@dataclass(frozen=True)
class CheckedUpload:
    file_name: str
    title: str
    mime_type: str
    data: bytes
    sha256: str
    visibility: str = "INTERNAL"


def _refuse(code: int, detail: str) -> HTTPException:
    return HTTPException(status_code=code, detail=detail)


def _too_large() -> HTTPException:
    return _refuse(status.HTTP_413_CONTENT_TOO_LARGE, "The file is larger than 5 MB.")


def display_file_name(name: str) -> str:
    """The name people see: the last part of the path, without control characters."""
    base = PurePosixPath(name.replace("\\", "/")).name
    return _CONTROL.sub("", base).strip()[:255]


def default_title(file_name: str) -> str:
    stem = file_name.rsplit(".", 1)[0]
    return re.sub(r"\s+", " ", re.sub(r"[_-]+", " ", stem)).strip()[:200]


def check_content(mime_type: str, data: bytes) -> None:
    """The content must match the extension, so a renamed file is refused."""
    if mime_type == "application/pdf":
        if not data.startswith(b"%PDF-"):
            raise _refuse(status.HTTP_422_UNPROCESSABLE_CONTENT, "This file is not a valid PDF.")
        return
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise _refuse(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "Text files must be saved as UTF-8 text."
        ) from None
    if "\x00" in text:
        raise _refuse(status.HTTP_422_UNPROCESSABLE_CONTENT, "This file is not a text file.")
    if not text.strip():
        raise _refuse(status.HTTP_422_UNPROCESSABLE_CONTENT, "The file has no text in it.")


async def read_upload(request: Request) -> CheckedUpload:
    """FastAPI dependency. Refuses oversized requests before reading the body."""
    length = request.headers.get("content-length")
    if length is None:
        raise _refuse(status.HTTP_411_LENGTH_REQUIRED, "The upload must say how large it is.")
    if not length.isdigit() or int(length) > MAX_REQUEST_BYTES:
        raise _too_large()
    if not request.headers.get("content-type", "").startswith("multipart/form-data"):
        raise _refuse(status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, "Send the file as multipart/form-data.")

    async with request.form(max_files=1, max_fields=3) as form:
        upload = form.get("file")
        title = form.get("title")
        visibility = form.get("visibility") or "INTERNAL"
        if visibility not in SOURCE_VISIBILITIES:
            raise _refuse(status.HTTP_422_UNPROCESSABLE_CONTENT, "Visibility must be INTERNAL or CUSTOMERS.")
        if not isinstance(upload, UploadFile) or not upload.filename:
            raise _refuse(status.HTTP_422_UNPROCESSABLE_CONTENT, "Choose a file to upload.")
        if title is not None and not isinstance(title, str):
            raise _refuse(status.HTTP_422_UNPROCESSABLE_CONTENT, "The title must be text.")
        data = await upload.read(MAX_SOURCE_BYTES + 1)
        file_name = display_file_name(upload.filename)

    extension = PurePosixPath(file_name.lower()).suffix
    mime_type = MIME_BY_EXTENSION.get(extension)
    if not file_name or mime_type is None:
        raise _refuse(
            status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, f"This file type isn't supported. Use {ACCEPTED_LABEL}."
        )
    if not data:
        raise _refuse(status.HTTP_422_UNPROCESSABLE_CONTENT, "The file is empty.")
    if len(data) > MAX_SOURCE_BYTES:
        raise _too_large()
    check_content(mime_type, data)

    title = re.sub(r"\s+", " ", title or "").strip()
    if len(title) > 200:
        raise _refuse(status.HTTP_422_UNPROCESSABLE_CONTENT, "The title can be at most 200 characters.")
    return CheckedUpload(
        file_name=file_name,
        title=title or default_title(file_name) or "Untitled document",
        mime_type=mime_type,
        data=data,
        sha256=hashlib.sha256(data).hexdigest(),
        visibility=visibility,
    )
