"""Kontrakt komponentu: jeden dla źródeł, transformacji i celów."""

from __future__ import annotations

from enum import Enum
from typing import Any, ClassVar

import polars as pl
from pydantic import BaseModel, Field

from .connections import RunContext


class Category(str, Enum):
    SOURCE = "source"
    TRANSFORM = "transform"
    TARGET = "target"
    TASK = "task"  # krok przepływu sterowania


class Component:
    """Klasa bazowa. Podklasa ustawia metadane, model konfiguracji i porty.

    Dane między komponentami płyną jako ``polars.LazyFrame``; silnik
    materializuje wynik każdego portu, żeby policzyć wiersze.
    """

    type: ClassVar[str]
    category: ClassVar[Category]
    title: ClassVar[str]
    description: ClassVar[str] = ""
    Config: ClassVar[type[BaseModel]]
    inputs: ClassVar[tuple[str, ...]] = ()
    # Wejścia, których nie trzeba podłączać (np. kolejne wejścia „Union”).
    optional_inputs: ClassVar[tuple[str, ...]] = ()
    outputs: ClassVar[tuple[str, ...]] = ()

    def __init__(self, config: dict[str, Any], context: "RunContext | None" = None):
        # Walidacja konfiguracji (pydantic) przy tworzeniu komponentu.
        self.config = self.Config.model_validate(config)
        self.context = context or RunContext()

    def execute(self, inputs: dict[str, pl.LazyFrame]) -> dict[str, pl.LazyFrame]:
        raise NotImplementedError

    @classmethod
    def describe(cls) -> dict[str, Any]:
        """Opis dla edytora: paleta + formularz (JSON Schema)."""
        return {
            "type": cls.type,
            "category": cls.category.value,
            "title": cls.title,
            "description": cls.description,
            "inputs": list(cls.inputs),
            "optionalInputs": list(cls.optional_inputs),
            "outputs": list(cls.outputs),
            "configSchema": cls.Config.model_json_schema(),
        }


def connection_field(kind: str, required: bool = True, **kw: Any) -> Any:
    """Pole konfiguracji wskazujące połączenie; edytor pokazuje listę połączeń danego typu."""
    extra = {"x-connection-kind": kind}
    title = kw.pop("title", "Połączenie")
    if required:
        return Field(title=title, json_schema_extra=extra, **kw)
    return Field(None, title=title, json_schema_extra=extra, **kw)
