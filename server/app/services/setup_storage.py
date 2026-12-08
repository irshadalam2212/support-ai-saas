"""Create or update the private knowledge base bucket, then prove the server can use it.

Run from the server folder:  python -m app.services.setup_storage
Safe to run again: an existing bucket is brought back to the agreed settings.
"""

from uuid import uuid4

import httpx

from app.core.config import get_settings
from app.services.storage import StorageError, storage_from_settings


def main() -> None:
    settings = get_settings()
    storage = storage_from_settings()
    if storage is None:
        raise SystemExit("Set SUPABASE_URL and SUPABASE_SECRET_KEY in server/.env first.")

    try:
        outcome = storage.ensure_bucket()
        print(f"Bucket '{settings.supabase_storage_bucket}' {outcome}: private, 5 MB limit, PDF/TXT/Markdown only.")

        # A round trip with a throwaway file, removed again at the end.
        path = f"_setup-check/{uuid4()}.txt"
        storage.upload(path, b"SupportAI storage check", "text/plain")
        try:
            if storage.download(path) != b"SupportAI storage check":
                raise SystemExit("The check file came back different from what was uploaded.")
            link = storage.signed_url(path, "check.txt")
            if httpx.get(link, timeout=15).status_code != 200:
                raise SystemExit("A signed download link was created but did not work.")
            public = httpx.get(f"{storage.base_url}/object/public/{storage.bucket}/{path}", timeout=15)
            if public.status_code == 200:
                raise SystemExit("WARNING: the bucket serves files publicly. Make it private in the Supabase dashboard.")
        finally:
            storage.delete([path])
    except StorageError as error:
        raise SystemExit(f"Storage check failed: {error} Check SUPABASE_URL and SUPABASE_SECRET_KEY.") from None

    print("Upload, download, signed link, and delete all work with the server key.")
    print("Confirmed the bucket does not serve files publicly.")


if __name__ == "__main__":
    main()
