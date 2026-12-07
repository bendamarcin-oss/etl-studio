"""Rejestr komponentów: typ -> klasa."""

from __future__ import annotations

from .component import Component

_REGISTRY: dict[str, type[Component]] = {}


def register(cls: type[Component]) -> type[Component]:
    if cls.type in _REGISTRY:
        raise ValueError(f"Komponent {cls.type!r} jest już zarejestrowany")
    _REGISTRY[cls.type] = cls
    return cls


def get(type_: str) -> type[Component]:
    _ensure_builtin()
    try:
        return _REGISTRY[type_]
    except KeyError:
        raise KeyError(f"Nieznany typ komponentu {type_!r}") from None


def all_components() -> list[type[Component]]:
    _ensure_builtin()
    return sorted(_REGISTRY.values(), key=lambda c: (c.category.value, c.type))


def _ensure_builtin() -> None:
    from . import components  # noqa: F401  (rejestracja przez import)
