"""Parametry i zmienne w konfiguracji: ``${nazwa}`` w dowolnym polu tekstowym.

``"${n}"`` (całe pole) daje wartość z zachowaniem typu, ``"a_${n}.csv"`` wstawia tekst,
``$${`` to dosłowne ``${``.
"""

from __future__ import annotations

import re
from typing import Any

_PLACEHOLDER = re.compile(r"\$\$\{|\$\{([A-Za-z_][A-Za-z0-9_]*)\}")
_WHOLE = re.compile(r"^\$\{([A-Za-z_][A-Za-z0-9_]*)\}$")


class UnknownParameter(KeyError):
    def __init__(self, name: str):
        super().__init__(name)
        self.name = name

    def __str__(self) -> str:
        return f"Nieznany parametr lub zmienna ${{{self.name}}}"


def names_in(value: Any) -> set[str]:
    """Nazwy użyte w wartości (rekurencyjnie)."""
    if isinstance(value, str):
        return {m.group(1) for m in _PLACEHOLDER.finditer(value) if m.group(1)}
    if isinstance(value, dict):
        return set().union(*(names_in(v) for v in value.values())) if value else set()
    if isinstance(value, list):
        return set().union(*(names_in(v) for v in value)) if value else set()
    return set()


def has_placeholder(value: Any) -> bool:
    return bool(names_in(value))


def substitute(value: Any, variables: dict[str, Any], *, strict: bool = True) -> Any:
    """Podstawia zmienne. ``strict=False`` zostawia nieznane nazwy bez zmian."""
    if isinstance(value, dict):
        return {k: substitute(v, variables, strict=strict) for k, v in value.items()}
    if isinstance(value, list):
        return [substitute(v, variables, strict=strict) for v in value]
    if not isinstance(value, str):
        return value
    whole = _WHOLE.match(value)
    if whole and whole.group(1) in variables:
        return variables[whole.group(1)]

    def repl(m: re.Match[str]) -> str:
        name = m.group(1)
        if name is None:
            return "${"
        if name in variables:
            v = variables[name]
            return "" if v is None else str(v)
        if strict:
            raise UnknownParameter(name)
        return m.group(0)

    return _PLACEHOLDER.sub(repl, value)
