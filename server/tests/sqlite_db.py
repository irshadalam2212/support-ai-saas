"""A real SQLAlchemy database in memory, for tests whose queries matter.

It covers query logic, not PostgreSQL behaviour such as Row Level Security,
which is tested in tests/postgres.
"""

import math
from contextlib import contextmanager

from sqlalchemy import CheckConstraint, create_engine, event, text
from sqlalchemy.pool import StaticPool

from app.db.base import Base
from app.models import ai, knowledge, support, workspace  # noqa: F401  (register every table)
from app.models.profile import _auth_metadata


def _cosine_distance(stored, query):
    if stored is None or query is None:
        return None
    a = [float(v) for v in stored.strip("[]").split(",")]
    b = [float(v) for v in query.strip("[]").split(",")]
    dot = sum(x * y for x, y in zip(a, b))
    norms = math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(y * y for y in b))
    return 1.0 - dot / norms if norms else None


@contextmanager
def _sqlite_compatible_tables():
    """Temporarily remove the PostgreSQL-only parts of the table definitions."""
    saved_constraints = {}
    saved_actions = []
    for table in Base.metadata.tables.values():
        saved_constraints[table] = set(table.constraints)
        table.constraints = {
            item for item in table.constraints
            if not (isinstance(item, CheckConstraint) and ("btrim" in str(item.sqltext) or "~" in str(item.sqltext)))
        }
        for key in table.foreign_key_constraints:
            if key.ondelete and "(" in key.ondelete:
                saved_actions.append((key, key.ondelete))
                key.ondelete = "SET NULL"
    index = next(
        item for item in workspace.WorkspaceInvitation.__table__.indexes
        if item.name == "uq_workspace_invitations_pending_email"
    )
    index.dialect_options["sqlite"]["where"] = text("status = 'PENDING'")
    try:
        yield
    finally:
        for table, constraints in saved_constraints.items():
            table.constraints = constraints
        for key, action in saved_actions:
            key.ondelete = action


def create_sqlite_engine():
    engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})

    @event.listens_for(engine, "connect")
    def prepare(connection, _record):
        for schema in ("public", "auth"):
            connection.execute(f"ATTACH DATABASE ':memory:' AS {schema}")
        # Stands in for PostgreSQL's function used to scope a transaction to a workspace.
        connection.create_function("set_config", 3, lambda _name, value, _local: value)
        # Stands in for pgvector's <=> operator (vectors are stored as text here).
        connection.create_function("cosine_distance", 2, _cosine_distance, deterministic=True)

    with _sqlite_compatible_tables():
        _auth_metadata.create_all(engine)
        Base.metadata.create_all(engine)
    with engine.begin() as connection:
        # Added by migration 0005 but deliberately not mapped on the Workspace model.
        connection.execute(
            text("ALTER TABLE public.workspaces ADD COLUMN last_ticket_number INTEGER NOT NULL DEFAULT 0")
        )
    return engine
