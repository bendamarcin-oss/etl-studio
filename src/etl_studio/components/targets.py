"""Cele danych."""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Literal

import polars as pl
from pydantic import BaseModel, Field

from ..component import Category, Component
from ..registry import register

_SQLITE_TYPES = {
    pl.Int8: "INTEGER", pl.Int16: "INTEGER", pl.Int32: "INTEGER", pl.Int64: "INTEGER",
    pl.UInt8: "INTEGER", pl.UInt16: "INTEGER", pl.UInt32: "INTEGER", pl.UInt64: "INTEGER",
    pl.Boolean: "INTEGER", pl.Float32: "REAL", pl.Float64: "REAL",
}


def _ensure_parent(path: str) -> None:
    Path(path).parent.mkdir(parents=True, exist_ok=True)


@register
class CsvTarget(Component):
    type = "target.csv"
    category = Category.TARGET
    title = "Zapis do CSV"
    inputs = ("in",)

    class Config(BaseModel):
        path: str
        separator: str = ","

    def execute(self, inputs):
        _ensure_parent(self.config.path)
        inputs["in"].collect().write_csv(self.config.path, separator=self.config.separator)
        return {}


@register
class ParquetTarget(Component):
    type = "target.parquet"
    category = Category.TARGET
    title = "Zapis do Parquet"
    inputs = ("in",)

    class Config(BaseModel):
        path: str

    def execute(self, inputs):
        _ensure_parent(self.config.path)
        inputs["in"].collect().write_parquet(self.config.path)
        return {}


@register
class SqliteTarget(Component):
    """Cel SQL na etap 0. PostgreSQL i SQL Server dojdą w etapie 2."""

    type = "target.sqlite"
    category = Category.TARGET
    title = "Tabela SQLite"
    inputs = ("in",)

    class Config(BaseModel):
        database: str
        table: str = Field(pattern=r"^[A-Za-z_][A-Za-z0-9_]*$")
        mode: Literal["append", "replace", "upsert"] = "append"
        key: list[str] = Field(default_factory=list, description="Klucz dla trybu upsert")

    def execute(self, inputs):
        c = self.config
        if c.mode == "upsert" and not c.key:
            raise ValueError("Tryb upsert wymaga pola 'key'")
        df = inputs["in"].collect()
        _ensure_parent(c.database)
        cols = df.columns
        q = lambda name: '"' + name.replace('"', '""') + '"'  # noqa: E731
        with sqlite3.connect(c.database) as con:
            if c.mode == "replace":
                con.execute(f"DROP TABLE IF EXISTS {q(c.table)}")
            col_defs = ", ".join(f"{q(n)} {_SQLITE_TYPES.get(t.base_type(), 'TEXT')}" for n, t in df.schema.items())
            pk = f", PRIMARY KEY ({', '.join(q(k) for k in c.key)})" if c.key else ""
            con.execute(f"CREATE TABLE IF NOT EXISTS {q(c.table)} ({col_defs}{pk})")
            placeholders = ", ".join("?" for _ in cols)
            verb = "INSERT OR REPLACE" if c.mode == "upsert" else "INSERT"
            con.executemany(
                f"{verb} INTO {q(c.table)} ({', '.join(q(n) for n in cols)}) VALUES ({placeholders})",
                df.rows(),
            )
        return {}
