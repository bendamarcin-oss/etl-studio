"""Transformacje. Wyrażenia zapisuje się w składni SQL (Polars sql_expr)."""

from __future__ import annotations

from typing import Literal

import polars as pl
from pydantic import BaseModel, Field

from ..component import Category, Component
from ..registry import register


@register
class Filter(Component):
    type = "transform.filter"
    category = Category.TRANSFORM
    title = "Filtr wierszy"
    description = "Zostawia wiersze spełniające warunek SQL, np. status = 'paid'."
    inputs = ("in",)
    outputs = ("out",)

    class Config(BaseModel):
        condition: str

    def execute(self, inputs):
        return {"out": inputs["in"].filter(pl.sql_expr(self.config.condition))}


@register
class Select(Component):
    type = "transform.select"
    category = Category.TRANSFORM
    title = "Wybór i zmiana nazw kolumn"
    inputs = ("in",)
    outputs = ("out",)

    class Config(BaseModel):
        columns: list[str] | None = Field(None, description="Pozostaw puste, żeby zachować wszystkie")
        rename: dict[str, str] = Field(default_factory=dict)

    def execute(self, inputs):
        lf = inputs["in"]
        if self.config.columns:
            lf = lf.select(self.config.columns)
        if self.config.rename:
            lf = lf.rename(self.config.rename)
        return {"out": lf}


class DerivedColumn(BaseModel):
    model_config = {"title": "Kolumna wyliczana"}

    name: str
    expression: str


@register
class Derive(Component):
    type = "transform.derive"
    category = Category.TRANSFORM
    title = "Kolumna wyliczana"
    description = "Dodaje lub nadpisuje kolumny z wyrażeń SQL, np. price * qty."
    inputs = ("in",)
    outputs = ("out",)

    class Config(BaseModel):
        columns: list[DerivedColumn]

    def execute(self, inputs):
        exprs = [pl.sql_expr(c.expression).alias(c.name) for c in self.config.columns]
        return {"out": inputs["in"].with_columns(exprs)}


@register
class Join(Component):
    type = "transform.join"
    category = Category.TRANSFORM
    title = "Złączenie"
    inputs = ("left", "right")
    outputs = ("out",)

    class Config(BaseModel):
        left_on: list[str]
        right_on: list[str] | None = Field(None, description="Domyślnie takie same jak left_on")
        how: Literal["inner", "left", "full", "semi", "anti"] = "inner"
        suffix: str = "_right"

    def execute(self, inputs):
        c = self.config
        return {
            "out": inputs["left"].join(
                inputs["right"],
                left_on=c.left_on,
                right_on=c.right_on or c.left_on,
                how=c.how,
                suffix=c.suffix,
            )
        }


class Aggregation(BaseModel):
    model_config = {"title": "Agregat"}

    name: str
    expression: str = Field(description="Wyrażenie SQL, np. sum(amount) albo count(*)")


@register
class Aggregate(Component):
    type = "transform.aggregate"
    category = Category.TRANSFORM
    title = "Agregacja"
    inputs = ("in",)
    outputs = ("out",)

    class Config(BaseModel):
        group_by: list[str] = Field(default_factory=list)
        aggregations: list[Aggregation]

    def execute(self, inputs):
        c = self.config
        aggs = [pl.sql_expr(a.expression).alias(a.name) for a in c.aggregations]
        lf = inputs["in"]
        out = lf.group_by(c.group_by, maintain_order=True).agg(aggs) if c.group_by else lf.select(aggs)
        return {"out": out}


class SortKey(BaseModel):
    model_config = {"title": "Klucz sortowania"}

    column: str = Field(title="Kolumna")
    descending: bool = Field(False, title="Malejąco")


@register
class Sort(Component):
    type = "transform.sort"
    category = Category.TRANSFORM
    title = "Sortowanie"
    inputs = ("in",)
    outputs = ("out",)

    class Config(BaseModel):
        keys: list[SortKey] = Field(title="Sortuj według", min_length=1)
        nulls_last: bool = Field(True, title="Puste wartości na końcu")

    def execute(self, inputs):
        c = self.config
        return {
            "out": inputs["in"].sort(
                [k.column for k in c.keys],
                descending=[k.descending for k in c.keys],
                nulls_last=c.nulls_last,
                maintain_order=True,
            )
        }


@register
class Distinct(Component):
    type = "transform.distinct"
    category = Category.TRANSFORM
    title = "Usuwanie duplikatów"
    description = "Zostawia jeden wiersz na każdą kombinację wskazanych kolumn (puste = wszystkie kolumny)."
    inputs = ("in",)
    outputs = ("out",)

    class Config(BaseModel):
        columns: list[str] = Field(default_factory=list, title="Kolumny")
        keep: Literal["first", "last"] = Field("first", title="Który wiersz zostawić")

    def execute(self, inputs):
        c = self.config
        return {"out": inputs["in"].unique(subset=c.columns or None, keep=c.keep, maintain_order=True)}


@register
class ConditionalSplit(Component):
    type = "transform.split"
    category = Category.TRANSFORM
    title = "Podział warunkowy"
    description = "Wiersze spełniające warunek idą na wyjście „match”, pozostałe (także NULL) na „rest”."
    inputs = ("in",)
    outputs = ("match", "rest")

    class Config(BaseModel):
        condition: str = Field(title="Warunek SQL", description="np. amount >= 100 AND country = 'PL'")

    def execute(self, inputs):
        cond = pl.sql_expr(self.config.condition).fill_null(False)
        lf = inputs["in"]
        return {"match": lf.filter(cond), "rest": lf.filter(~cond)}


@register
class Lookup(Component):
    type = "transform.lookup"
    category = Category.TRANSFORM
    title = "Lookup"
    description = (
        "Dopisuje kolumny z tabeli referencyjnej po kluczu. Wiersze bez dopasowania idą na wyjście "
        "„no_match” (jak Lookup w SSIS). Duplikaty klucza w referencji: brany pierwszy wiersz."
    )
    inputs = ("in", "ref")
    outputs = ("match", "no_match")

    class Config(BaseModel):
        keys: list[str] = Field(title="Kolumny klucza (wejście)", min_length=1)
        ref_keys: list[str] | None = Field(None, title="Kolumny klucza (referencja)", description="Puste = takie same")
        columns: list[str] = Field(default_factory=list, title="Kolumny do dopisania", description="Puste = wszystkie")

    def execute(self, inputs):
        c = self.config
        ref_keys = c.ref_keys or c.keys
        if len(ref_keys) != len(c.keys):
            raise ValueError("Liczba kolumn klucza w wejściu i referencji musi być taka sama")
        ref = inputs["ref"]
        if c.columns:
            ref = ref.select([*ref_keys, *[col for col in c.columns if col not in ref_keys]])
        ref = ref.unique(subset=ref_keys, keep="first", maintain_order=True)
        lf = inputs["in"]
        return {
            "match": lf.join(ref, left_on=c.keys, right_on=ref_keys, how="inner", maintain_order="left"),
            "no_match": lf.join(ref, left_on=c.keys, right_on=ref_keys, how="anti", maintain_order="left"),
        }


@register
class Union(Component):
    type = "transform.union"
    category = Category.TRANSFORM
    title = "Union (scalanie)"
    description = "Łączy wiersze z 2–4 wejść. Brakujące kolumny są uzupełniane wartościami NULL."
    inputs = ("in1", "in2", "in3", "in4")
    optional_inputs = ("in3", "in4")
    outputs = ("out",)

    class Config(BaseModel):
        source_column: str | None = Field(
            None, title="Kolumna ze źródłem", description="Opcjonalnie: nazwa kolumny z nazwą wejścia"
        )

    def execute(self, inputs):
        frames = []
        for port in self.inputs:
            if port in inputs:
                lf = inputs[port]
                if self.config.source_column:
                    lf = lf.with_columns(pl.lit(port).alias(self.config.source_column))
                frames.append(lf)
        return {"out": pl.concat(frames, how="diagonal_relaxed")}


CAST_TYPES = {
    "tekst": pl.String,
    "liczba całkowita": pl.Int64,
    "liczba dziesiętna": pl.Float64,
    "logiczna": pl.Boolean,
    "data": pl.Date,
    "data i czas": pl.Datetime,
}


class CastColumn(BaseModel):
    model_config = {"title": "Konwersja"}

    column: str = Field(title="Kolumna")
    to: Literal["tekst", "liczba całkowita", "liczba dziesiętna", "logiczna", "data", "data i czas"] = Field(
        title="Typ docelowy"
    )
    format: str | None = Field(
        None, title="Format daty", description="Dla tekstu na datę, np. %d.%m.%Y albo %Y-%m-%d %H:%M"
    )
    decimal_comma: bool = Field(False, title="Przecinek dziesiętny", description="Np. 12,50 → 12.5")


@register
class Cast(Component):
    type = "transform.cast"
    category = Category.TRANSFORM
    title = "Konwersja typów"
    description = "Zmienia typy kolumn, np. tekst ze strony na liczbę albo datę."
    inputs = ("in",)
    outputs = ("out",)

    class Config(BaseModel):
        columns: list[CastColumn] = Field(title="Kolumny", min_length=1)
        strict: bool = Field(
            False, title="Błąd przy nieudanej konwersji", description="Wyłączone: wartość, której nie da się zamienić, staje się NULL"
        )

    def execute(self, inputs):
        c = self.config
        exprs = []
        for col in c.columns:
            target = CAST_TYPES[col.to]
            e = pl.col(col.column)
            if col.decimal_comma and target in (pl.Float64, pl.Int64):
                e = e.cast(pl.String).str.replace_all(r"[\s ]", "").str.replace(",", ".")
            if target in (pl.Date, pl.Datetime):
                # Tekst na datę: polars nie rzutuje tekstu na datę przez cast; bez formatu rozpoznaje ISO.
                e = e.cast(pl.String).str.strptime(target, col.format, strict=c.strict)
            elif target in (pl.Float64, pl.Int64) and col.decimal_comma:
                e = e.cast(pl.Float64, strict=c.strict)
                if target is pl.Int64:
                    e = e.cast(pl.Int64, strict=c.strict)
            else:
                e = e.cast(target, strict=c.strict)
            exprs.append(e.alias(col.column))
        return {"out": inputs["in"].with_columns(exprs)}


@register
class Explode(Component):
    type = "transform.explode"
    category = Category.TRANSFORM
    title = "Rozwiń listę"
    description = (
        "Kolumna z listą (np. 'rates' z API) staje się osobnymi wierszami; "
        "pola obiektów stają się kolumnami. Pozostałe kolumny są powielane."
    )
    inputs = ("in",)
    outputs = ("out",)

    class Config(BaseModel):
        column: str = Field(title="Kolumna z listą")
        unnest: bool = Field(True, title="Rozbij obiekty na kolumny")
        prefix: str | None = Field(None, title="Prefiks nowych kolumn", description="np. 'rate_' przy konflikcie nazw")

    def execute(self, inputs):
        c = self.config
        lf = inputs["in"]
        schema = lf.collect_schema()
        if c.column not in schema:
            raise ValueError(f"Brak kolumny {c.column!r}. Dostępne: {', '.join(schema.names())}")
        lf = lf.explode(c.column)
        inner = schema[c.column]
        inner = getattr(inner, "inner", inner)
        if c.unnest and isinstance(inner, pl.Struct):
            fields = [f.name for f in inner.fields]
            names = [f"{c.prefix or ''}{f}" for f in fields]
            clash = set(names) & (set(schema.names()) - {c.column})
            if clash:
                raise ValueError(f"Kolumny już istnieją: {', '.join(sorted(clash))}; ustaw prefiks")
            lf = lf.with_columns(
                [pl.col(c.column).struct.field(f).alias(n) for f, n in zip(fields, names)]
            ).drop(c.column)
        return {"out": lf}
