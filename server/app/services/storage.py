"""Private Supabase Storage for knowledge base files.

Only the server talks to Storage, with the secret key from server/.env. Object
paths are built here from database IDs, never from anything a user sends, and
the bucket is private: files leave it only through short-lived signed links.
"""

import logging
import re
import unicodedata
from functools import lru_cache
from pathlib import PurePosixPath
from urllib.parse import quote
from uuid import UUID

import httpx
from fastapi import HTTPException, status

from app.core.config import get_settings
from app.models.knowledge import MAX_SOURCE_BYTES, SOURCE_MIME_TYPES

logger = logging.getLogger(__name__)

SIGNED_URL_SECONDS = 60
_UNSAFE = re.compile(r"[^A-Za-z0-9._-]+")


class StorageError(Exception):
    """Storage refused or could not be reached. The message is safe to show."""


class ObjectNotFound(StorageError):
    pass


def safe_file_name(name: str) -> str:
    """An ASCII name that is safe in a Storage path, keeping the extension."""
    base = PurePosixPath(name.replace("\\", "/")).name
    base = unicodedata.normalize("NFKD", base).encode("ascii", "ignore").decode("ascii")
    stem, dot, extension = base.rpartition(".")
    if not dot:
        stem, extension = base, ""
    stem = _UNSAFE.sub("-", stem).strip("-._")[:100] or "document"
    extension = _UNSAFE.sub("", extension).lower()[:10]
    return f"{stem}.{extension}" if extension else stem


def object_path(workspace_id: UUID, source_id: UUID, file_name: str) -> str:
    return f"{workspace_id}/{source_id}/{safe_file_name(file_name)}"


def _quoted(path: str) -> str:
    return "/".join(quote(part, safe="") for part in path.split("/"))


class SupabaseStorage:
    def __init__(self, supabase_url: str, secret_key: str, bucket: str, transport: httpx.BaseTransport | None = None):
        self.base_url = f"{supabase_url.rstrip('/')}/storage/v1"
        self.bucket = bucket
        self._client = httpx.Client(
            base_url=self.base_url,
            headers={"apikey": secret_key, "Authorization": f"Bearer {secret_key}"},
            timeout=httpx.Timeout(30, connect=10),
            transport=transport,
        )

    def _request(self, method: str, url: str, action: str, **kwargs) -> httpx.Response:
        try:
            response = self._client.request(method, url, **kwargs)
        except httpx.RequestError as error:
            logger.warning("Storage %s failed: %s", action, type(error).__name__)
            raise StorageError("File storage could not be reached. Try again in a moment.") from None
        if response.status_code == 404 or (response.status_code == 400 and "not found" in response.text.lower()):
            raise ObjectNotFound("The stored file was not found.")
        if response.status_code >= 400:
            # Logs the status only: Storage replies may echo paths or request details.
            logger.warning("Storage %s failed with HTTP %s", action, response.status_code)
            raise StorageError("File storage refused the request. Try again in a moment.")
        return response

    def upload(self, path: str, data: bytes, content_type: str) -> None:
        self._request(
            "POST",
            f"/object/{self.bucket}/{_quoted(path)}",
            "upload",
            content=data,
            headers={"Content-Type": content_type, "x-upsert": "false", "Cache-Control": "no-store"},
        )

    def download(self, path: str) -> bytes:
        return self._request("GET", f"/object/authenticated/{self.bucket}/{_quoted(path)}", "download").content

    def delete(self, paths: list[str]) -> None:
        """Removing a file that is already gone is not an error."""
        if paths:
            self._request("DELETE", f"/object/{self.bucket}", "delete", json={"prefixes": paths})

    def signed_url(self, path: str, download_name: str, expires_in: int = SIGNED_URL_SECONDS) -> str:
        response = self._request(
            "POST", f"/object/sign/{self.bucket}/{_quoted(path)}", "signing", json={"expiresIn": expires_in}
        )
        signed = response.json().get("signedURL") or response.json().get("signedUrl")
        if not signed:
            raise StorageError("File storage did not return a download link.")
        # download= makes the browser save the file instead of opening it.
        return f"{self.base_url}{signed}&download={quote(safe_file_name(download_name), safe='')}"

    def ensure_bucket(self) -> str:
        """Create the private bucket, or bring an existing one back to the agreed settings."""
        settings = {
            "public": False,
            "file_size_limit": MAX_SOURCE_BYTES,
            "allowed_mime_types": list(SOURCE_MIME_TYPES),
        }
        try:
            self._request("GET", f"/bucket/{self.bucket}", "bucket lookup")
        except ObjectNotFound:
            self._request("POST", "/bucket", "bucket creation", json={"id": self.bucket, "name": self.bucket, **settings})
            return "created"
        self._request("PUT", f"/bucket/{self.bucket}", "bucket update", json={"id": self.bucket, **settings})
        return "updated"


@lru_cache
def _storage(supabase_url: str, secret_key: str, bucket: str) -> SupabaseStorage:
    return SupabaseStorage(supabase_url, secret_key, bucket)


def storage_from_settings() -> SupabaseStorage | None:
    settings = get_settings()
    if not settings.supabase_url or not settings.supabase_secret_key:
        return None
    return _storage(settings.supabase_url, settings.supabase_secret_key.get_secret_value(), settings.supabase_storage_bucket)


def get_storage() -> SupabaseStorage:
    """FastAPI dependency. Endpoints that need Storage refuse cleanly when it isn't set up."""
    storage = storage_from_settings()
    if storage is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="File storage is not configured on the server.",
        )
    return storage
