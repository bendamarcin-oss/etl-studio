"""Model przepływu: graf komponentów zapisany w JSON.

Ten sam plik czyta edytor (do rysowania na kanwie) i silnik (do wykonania).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator


class PortRef(BaseModel):
    node: str
    port: str

    @classmethod
    def parse(cls, value: str) -> "PortRef":
        node, sep, port = value.partition(".")
        if not sep or not node or not port:
            raise ValueError(f"Oczekiwano 'węzeł.port', otrzymano {value!r}")
        return cls(node=node, port=port)

    def __str__(self) -> str:
        return f"{self.node}.{self.port}"


class Node(BaseModel):
    id: str
    type: str
    config: dict[str, Any] = Field(default_factory=dict)
    # Pozycja na kanwie: silnik jej nie używa, edytor tak.
    position: dict[str, float] | None = None


class Edge(BaseModel):
    from_: str = Field(alias="from")
    to: str
    # Tylko w przepływie sterowania: warunek na zmiennych, np. "wiersze > 0".
    condition: str | None = None

    model_config = {"populate_by_name": True}

    @field_validator("from_", "to")
    @classmethod
    def _check_ref(cls, v: str) -> str:
        PortRef.parse(v)
        return v

    @property
    def source(self) -> PortRef:
        return PortRef.parse(self.from_)

    @property
    def target(self) -> PortRef:
        return PortRef.parse(self.to)


class Flow(BaseModel):
    id: str
    name: str | None = None
    # "data": przepływ danych (komponenty i porty z danymi);
    # "control": przepływ sterowania (kroki połączone ścieżkami OK/Błąd/Zawsze).
    kind: Literal["data", "control"] = "data"
    # Parametry z wartościami domyślnymi; w konfiguracji używa się ich jako ${nazwa}.
    parameters: dict[str, Any] = Field(default_factory=dict)
    nodes: list[Node]
    edges: list[Edge] = Field(default_factory=list)

    @classmethod
    def load(cls, path: str | Path) -> "Flow":
        return cls.model_validate(json.loads(Path(path).read_text(encoding="utf-8")))

    def node(self, node_id: str) -> Node:
        for n in self.nodes:
            if n.id == node_id:
                return n
        raise KeyError(node_id)
