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
