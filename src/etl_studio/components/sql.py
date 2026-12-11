"""Źródło i cel SQL (PostgreSQL, SQL Server, SQLite) przez SQLAlchemy."""

from __future__ import annotations

import logging

from typing import Literal

import polars as pl
import sqlalchemy as sa
from pydantic import BaseModel, Field, model_validator

from ..component import Category, Component, connection_field
from ..registry import register

_IDENT = r"^[A-Za-z_][A-Za-z0-9_]*$"
CHUNK = 5000


def _sa_type(dtype: pl.DataType) -> sa.types.TypeEngine:
    base = dtype.base_type()
    if base in (pl.Int8, pl.Int16, pl.Int32, pl.UInt8, pl.UInt16):
        return sa.Integer()
    if base in (pl.Int64, pl.UInt32, pl.UInt64):
        return sa.BigInteger()
    if base in (pl.Float32, pl.Float64):
        return sa.Float()
    if base == pl.Decimal:
        return sa.Numeric(38, getattr(dtype, "scale", None) or 6)
    if base == pl.Boolean:
        return sa.Boolean()
    if base == pl.Date:
        return sa.Date()
    if base == pl.Datetime:
        return sa.DateTime(timezone=getattr(dtype, "time_zone", None) is not None)
    if base == pl.Time:
        return sa.Time()
    return sa.Text()


@register
class SqlSource(Component):
    type = "source.sql"
    category = Category.SOURCE
    title = "Baza SQL"
    description = "Czyta tabelę albo wynik zapytania SQL."
    outputs = ("out",)

    class Config(BaseModel):
        connection: str = connection_field("sql")
        table: str | None = Field(None, title="Tabela", description="Albo tabela, albo zapytanie")
        db_schema: str | None = Field(None, title="Schemat", description="np. dbo, public")
        query: str | None = Field(None, title="Zapytanie SQL", json_schema_extra={"format": "textarea"})

        @model_validator(mode="after")
        def _one_of(self):
            if bool(self.table) == bool(self.query):
                raise ValueError("Podaj tabelę albo zapytanie (dokładnie jedno)")
            return self

    def execute(self, inputs):
        c = self.config
        engine = self.context.connection(c.connection, "sql").engine()
        try:
            if c.query:
                stmt = sa.text(c.query)
            else:
                stmt = sa.select(sa.Table(c.table, sa.MetaData(), schema=c.db_schema, autoload_with=engine))
            with engine.connect() as conn:
                result = conn.execute(stmt)
                cols = list(result.keys())
                rows = result.fetchall()
            df = pl.DataFrame([tuple(r) for r in rows], schema=cols, orient="row", infer_schema_length=None)
        finally:
            engine.dispose()
        return {"out": df.lazy()}


@register
class SqlTarget(Component):
    type = "target.sql"
    category = Category.TARGET
    title = "Tabela SQL"
    description = "Zapisuje do tabeli: dopisanie, zastąpienie albo upsert po kluczu."
    inputs = ("in",)

    class Config(BaseModel):
        connection: str = connection_field("sql")
        table: str = Field(title="Tabela", pattern=_IDENT)
        db_schema: str | None = Field(None, title="Schemat", pattern=_IDENT)
        mode: Literal["append", "replace", "upsert"] = Field("append", title="Tryb")
        key: list[str] = Field(default_factory=list, title="Klucz (dla upsert)")
        create_table: bool = Field(True, title="Utwórz tabelę, jeśli nie istnieje")

        @model_validator(mode="after")
        def _key(self):
            if self.mode == "upsert" and not self.key:
                raise ValueError("Tryb upsert wymaga klucza")
            return self

    def execute(self, inputs):
        c = self.config
        df = inputs["in"].collect()
        engine = self.context.connection(c.connection, "sql").engine()
        try:
            with engine.begin() as conn:
                table = self._prepare_table(conn, df)
                if c.mode == "upsert":
                    self._delete_existing(conn, table, df)
                rows = df.to_dicts()
                for i in range(0, len(rows), CHUNK):
                    conn.execute(table.insert(), rows[i : i + CHUNK])
                logging.getLogger("etl_studio.components").info(
                    "    zapis do %s%s: %d wierszy (%s)", f"{c.db_schema}." if c.db_schema else "", c.table, len(rows), c.mode)
        finally:
            engine.dispose()
        return {}

    def _prepare_table(self, conn, df: pl.DataFrame) -> sa.Table:
        c = self.config
        md = sa.MetaData()
        insp = sa.inspect(conn)
        exists = insp.has_table(c.table, schema=c.db_schema)
        if exists and c.mode == "replace":
            sa.Table(c.table, md, schema=c.db_schema, autoload_with=conn).drop(conn)
            md = sa.MetaData()
            exists = False
        if exists:
            table = sa.Table(c.table, md, schema=c.db_schema, autoload_with=conn)
            missing = set(df.columns) - set(table.c.keys())
            if missing:
                raise ValueError(f"Tabela {c.table!r} nie ma kolumn: {', '.join(sorted(missing))}")
            return table
        if not c.create_table:
            raise ValueError(f"Tabela {c.table!r} nie istnieje, a tworzenie jest wyłączone")
        cols = [
            sa.Column(name, _sa_type(dtype), primary_key=name in c.key, nullable=name not in c.key)
            for name, dtype in df.schema.items()
        ]
        table = sa.Table(c.table, md, *cols, schema=c.db_schema)
        table.create(conn)
        return table

    def _delete_existing(self, conn, table: sa.Table, df: pl.DataFrame) -> None:
        keys = self.config.key
        missing = set(keys) - set(df.columns)
        if missing:
            raise ValueError(f"Brak kolumn klucza w danych: {', '.join(sorted(missing))}")
        if df.is_empty():
            return
        if len(keys) == 1:
            k = keys[0]
            values = df[k].unique().to_list()
            for i in range(0, len(values), 1000):
                conn.execute(table.delete().where(table.c[k].in_(values[i : i + 1000])))
        else:
            cond = sa.and_(*[table.c[k] == sa.bindparam(f"k_{k}") for k in keys])
            params = [{f"k_{k}": r[k] for k in keys} for r in df.select(keys).unique().to_dicts()]
            conn.execute(table.delete().where(cond), params)
