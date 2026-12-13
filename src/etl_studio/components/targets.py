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
        path: str = Field(title="Plik")
        separator: str = Field(",", title="Separator", description="; dla polskiego Excela")
        bom: bool = Field(False, title="Dla Excela (UTF-8 z BOM)", description="Excel poprawnie pokaże polskie znaki")

    def execute(self, inputs):
        c = self.config
        _ensure_parent(c.path)
        inputs["in"].collect().write_csv(c.path, separator=c.separator, include_bom=c.bom)
        return {}


@register
class ExcelTarget(Component):
    type = "target.excel"
    category = Category.TARGET
    title = "Zapis do Excela"
    description = "Zapisuje dane jako arkusz .xlsx (tabela z filtrem, dopasowane szerokości kolumn)."
    inputs = ("in",)

    class Config(BaseModel):
        path: str = Field(title="Plik .xlsx", description=r"np. D:\raporty\kursy_${data_do}.xlsx")
        sheet: str = Field("Dane", title="Arkusz", min_length=1, max_length=31)
        if_exists: Literal["replace_file", "replace_sheet"] = Field(
            "replace_file", title="Gdy plik istnieje",
            description="replace_file: nowy plik; replace_sheet: podmień tylko ten arkusz, pozostałe zostaw",
        )
        decimals: int = Field(4, ge=0, le=10, title="Miejsca po przecinku (liczby)")
        freeze_header: bool = Field(True, title="Zablokuj wiersz nagłówków")

    def execute(self, inputs):
        import xlsxwriter

        c = self.config
        df = inputs["in"].collect()
        path = Path(c.path)
        sheets: dict[str, pl.DataFrame] = {}
        if c.if_exists == "replace_sheet" and path.is_file():
            # Pozostałe arkusze przepisujemy w tej samej kolejności (dane zostają, formatowanie jest domyślne).
            sheets = dict(pl.read_excel(path, sheet_id=0, raise_if_empty=False))
        sheets[c.sheet] = df
        _ensure_parent(c.path)
        with xlsxwriter.Workbook(str(path)) as wb:
            for name, d in sheets.items():
                d.write_excel(
                    wb, worksheet=name, autofit=True, float_precision=c.decimals,
                    freeze_panes="A2" if c.freeze_header and name == c.sheet else None,
                    table_style="Table Style Light 9",
                )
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
