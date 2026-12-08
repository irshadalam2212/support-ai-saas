"""pgvector support without relying on the search path.

pgvector lives in Supabase's `extensions` schema, which is not on the restricted
API role's search path, so the type and the distance operator are always written
with their schema: extensions.vector(n) and OPERATOR(extensions.<=>).
Other databases (the SQLite test helper) store vectors as text.
"""

from sqlalchemy import Float, Text
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.sql import bindparam
from sqlalchemy.sql.functions import FunctionElement
from sqlalchemy.types import TypeDecorator, UserDefinedType


def _format(values) -> str:
    return "[" + ",".join(repr(float(v)) for v in values) + "]"


def _parse(text: str) -> list[float]:
    return [float(v) for v in text.strip("[]").split(",") if v]


class _PgVector(UserDefinedType):
    cache_ok = True

    def __init__(self, dimensions: int):
        self.dimensions = dimensions

    def get_col_spec(self, **_kw) -> str:
        return f"extensions.vector({self.dimensions})"


class Vector(TypeDecorator):
    """A fixed-size embedding. Python side: a list of floats."""

    impl = Text
    cache_ok = True

    def __init__(self, dimensions: int):
        super().__init__()
        self.dimensions = dimensions

    def load_dialect_impl(self, dialect):
        if dialect.name == "postgresql":
            return dialect.type_descriptor(_PgVector(self.dimensions))
        return dialect.type_descriptor(Text())

    def process_bind_param(self, value, _dialect):
        if value is None:
            return None
        if len(value) != self.dimensions:
            raise ValueError(f"Expected {self.dimensions} values, got {len(value)}")
        return _format(value)

    def process_result_value(self, value, _dialect):
        return None if value is None else _parse(value)

    def bind_expression(self, bindvalue):
        # On PostgreSQL the parameter is sent as text; cast it to the vector type.
        return _vector_cast(bindvalue, self.dimensions)


class _vector_cast(FunctionElement):
    inherit_cache = True

    def __init__(self, value, dimensions: int):
        self.dimensions = dimensions
        super().__init__(value)


@compiles(_vector_cast)
def _cast_default(element, compiler, **kw):
    return compiler.process(element.clauses, **kw)


@compiles(_vector_cast, "postgresql")
def _cast_postgresql(element, compiler, **kw):
    return f"CAST({compiler.process(element.clauses, **kw)} AS extensions.vector({element.dimensions}))"


class cosine_distance(FunctionElement):
    """0 for the same direction, 1 for unrelated, 2 for opposite."""

    type = Float()
    inherit_cache = True
    name = "cosine_distance"


@compiles(cosine_distance)
def _distance_default(element, compiler, **kw):
    return f"cosine_distance({compiler.process(element.clauses, **kw)})"


@compiles(cosine_distance, "postgresql")
def _distance_postgresql(element, compiler, **kw):
    column, query = list(element.clauses)
    return f"({compiler.process(column, **kw)} OPERATOR(extensions.<=>) {compiler.process(query, **kw)})"


def query_vector(values: list[float], dimensions: int):
    """A question's embedding as a query parameter of the right type."""
    return bindparam(None, values, type_=Vector(dimensions))
