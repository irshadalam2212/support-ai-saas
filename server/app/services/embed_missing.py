"""Queue Ready documents whose sections have no vector from the configured model.

Run from the server folder, with the worker running:

    python -m app.services.embed_missing            # list what would be queued
    python -m app.services.embed_missing --queue    # queue it
    python -m app.services.embed_missing --all --queue   # every Ready document

Use it once after upgrading to embeddings, and again after changing
GEMINI_EMBEDDING_MODEL. Use --all after a change to how documents are split. Each document is processed again from its stored file;
its sections are replaced as a whole, so nothing is duplicated.

It looks across every workspace, so it uses the admin connection
(MIGRATION_DATABASE_URL), like Alembic.
"""

import argparse
from uuid import UUID

from sqlalchemy import create_engine, or_, select, update
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.db.session import build_sqlalchemy_url
from app.models import ai, knowledge, profile, support, workspace  # noqa: F401  (every table)
from app.models.knowledge import DocumentChunk, KnowledgeSource
from app.services.knowledge_queue import QueueUnavailable, enqueue_source


def documents_to_embed(db: Session, model: str, *, everything: bool = False) -> list[tuple[UUID, UUID, str]]:
    """Ready documents with at least one section lacking a vector from `model`, or all of them."""
    missing = (
        select(DocumentChunk.source_id)
        .where(or_(DocumentChunk.embedding_model.is_(None), DocumentChunk.embedding_model != model))
        .distinct()
    )
    ready = KnowledgeSource.status == "READY"
    return [
        (row.workspace_id, row.id, row.title)
        for row in db.execute(
            select(KnowledgeSource.workspace_id, KnowledgeSource.id, KnowledgeSource.title)
            .where(ready if everything else ready & KnowledgeSource.id.in_(missing))
            .order_by(KnowledgeSource.created_at)
        )
    ]


def queue_documents(db: Session, documents: list[tuple[UUID, UUID, str]], enqueue=enqueue_source) -> int:
    """Mark each document PENDING and hand it to the worker."""
    queued = 0
    for workspace_id, source_id, _title in documents:
        changed = db.execute(
            update(KnowledgeSource)
            .where(KnowledgeSource.id == source_id, KnowledgeSource.status == "READY")
            .values(status="PENDING", error_message=None, processing_started_at=None, attempts=0)
        ).rowcount
        db.commit()
        if not changed:
            continue
        try:
            enqueue(workspace_id, source_id)
        except Exception:
            # Nothing will process it, so it must not sit as Pending.
            db.execute(update(KnowledgeSource).where(KnowledgeSource.id == source_id).values(status="READY"))
            db.commit()
            raise
        queued += 1
    return queued


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--queue", action="store_true", help="queue the documents instead of only listing them")
    parser.add_argument("--all", action="store_true", help="every Ready document, not only those missing vectors")
    args = parser.parse_args()

    settings = get_settings()
    if not settings.migration_database_url:
        raise SystemExit("Set MIGRATION_DATABASE_URL in server/.env first.")
    model = settings.gemini_embedding_model
    engine = create_engine(build_sqlalchemy_url(settings.migration_database_url))
    try:
        with Session(engine) as db:
            documents = documents_to_embed(db, model, everything=args.all)
            if args.all:
                print(f"{len(documents)} Ready document(s) to prepare again.")
            else:
                print(f"{len(documents)} Ready document(s) need vectors from {model}.")
            for _workspace, source_id, title in documents:
                print(f"  {source_id}  {title}")
            if not args.queue or not documents:
                if documents:
                    print("Run again with --queue to process them (the worker must be running).")
                return
            try:
                queued = queue_documents(db, documents)
            except QueueUnavailable as error:
                raise SystemExit(f"Could not queue: {error} Set REDIS_URL in server/.env.") from None
            print(f"Queued {queued} document(s). They show Pending, then Ready, on the Knowledge base page.")
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
