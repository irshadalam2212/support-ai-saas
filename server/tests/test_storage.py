"""Private Storage client, tested against a fake Supabase Storage server."""

import json
from uuid import UUID

import httpx
import pytest
from fastapi import HTTPException

from app.core.config import Settings, get_settings
from app.services import storage as storage_module
from app.services.storage import (
    ObjectNotFound,
    StorageError,
    SupabaseStorage,
    get_storage,
    object_path,
    safe_file_name,
)

from fake_storage import FakeStorage

SECRET = "sb_secret_test_value"


@pytest.fixture
def fake():
    return FakeStorage()


@pytest.fixture
def storage(fake):
    return SupabaseStorage("https://project.supabase.co/", SECRET, "knowledge-sources", transport=httpx.MockTransport(fake))


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("Refund policy.pdf", "Refund-policy.pdf"),
        ("../../etc/passwd", "passwd"),
        ("C:\\Users\\me\\Guide.MD", "Guide.md"),
        ("Résumé – final (2).txt", "Resume-final-2.txt"),
        ("....pdf", "document.pdf"),
        ("日本語.md", "document.md"),
        ("no-extension", "no-extension"),
        (".hidden.txt", "hidden.txt"),
        ("a" * 300 + ".pdf", "a" * 100 + ".pdf"),
    ],
)
def test_file_names_are_made_safe_for_storage_paths(name, expected):
    assert safe_file_name(name) == expected


def test_object_paths_come_from_ids_and_cannot_escape_their_folder():
    workspace, source = UUID(int=1), UUID(int=2)
    path = object_path(workspace, source, "../../other-workspace/file.pdf")
    assert path == f"{workspace}/{source}/file.pdf"


def test_requests_carry_the_server_key(storage, fake):
    storage.upload("w/s/a.txt", b"hello", "text/plain")
    request = fake.requests[0]
    assert request.headers["apikey"] == SECRET
    assert request.headers["authorization"] == f"Bearer {SECRET}"
    assert request.headers["x-upsert"] == "false"
    assert request.headers["content-type"] == "text/plain"
    assert str(request.url) == "https://project.supabase.co/storage/v1/object/knowledge-sources/w/s/a.txt"


def test_upload_download_and_delete_round_trip(storage, fake):
    storage.upload("w/s/a.txt", b"hello", "text/plain")
    assert storage.download("w/s/a.txt") == b"hello"
    storage.delete(["w/s/a.txt"])
    with pytest.raises(ObjectNotFound):
        storage.download("w/s/a.txt")
    # Deleting what is already gone is fine.
    storage.delete(["w/s/a.txt"])


def test_an_existing_file_is_never_overwritten(storage):
    storage.upload("w/s/a.txt", b"first", "text/plain")
    with pytest.raises(StorageError):
        storage.upload("w/s/a.txt", b"second", "text/plain")
    assert storage.download("w/s/a.txt") == b"first"


def test_signed_links_expire_after_a_minute_and_download_the_file(storage, fake):
    link = storage.signed_url("w/s/a b.pdf", "Refund policy.pdf")
    request = fake.requests[0]
    assert request.url.raw_path == b"/storage/v1/object/sign/knowledge-sources/w/s/a%20b.pdf"
    assert json.loads(request.content) == {"expiresIn": 60}
    assert link.startswith("https://project.supabase.co/storage/v1/object/sign/knowledge-sources/")
    assert link.endswith("?token=abc&download=Refund-policy.pdf")


def test_storage_errors_are_safe_to_show(storage, fake):
    fake.fail_with = 500
    with pytest.raises(StorageError) as error:
        storage.upload("w/s/a.txt", b"x", "text/plain")
    assert "secret" not in str(error.value) and "path" not in str(error.value)


def test_network_failures_become_storage_errors():
    def unreachable(request):
        raise httpx.ConnectError("boom", request=request)

    storage = SupabaseStorage("https://project.supabase.co", SECRET, "b", transport=httpx.MockTransport(unreachable))
    with pytest.raises(StorageError, match="could not be reached"):
        storage.download("x")


def test_the_bucket_is_created_private_then_kept_in_line(storage, fake):
    assert storage.ensure_bucket() == "created"
    created = json.loads(fake.requests[-1].content)
    assert created == {
        "id": "knowledge-sources",
        "name": "knowledge-sources",
        "public": False,
        "file_size_limit": 5 * 1024 * 1024,
        "allowed_mime_types": ["application/pdf", "text/plain", "text/markdown"],
    }
    assert storage.ensure_bucket() == "updated"
    assert fake.requests[-1].method == "PUT"
    assert json.loads(fake.requests[-1].content)["public"] is False


def test_endpoints_refuse_cleanly_when_storage_is_not_configured(monkeypatch):
    monkeypatch.setattr(storage_module, "get_settings", lambda: Settings(_env_file=None, supabase_url="https://x.supabase.co"))
    with pytest.raises(HTTPException) as error:
        get_storage()
    assert error.value.status_code == 503


def test_the_secret_key_is_hidden_when_settings_are_printed():
    settings = Settings(_env_file=None, supabase_secret_key=SECRET)
    assert SECRET not in repr(settings) and SECRET not in str(settings.model_dump())
    get_settings.cache_clear()
