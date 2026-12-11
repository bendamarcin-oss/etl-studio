"""Bezpieczne wyrażenia dla warunków i zmiennych, np. ``wiersze > 0 and status == 'nowy'``.

Dozwolone: liczby, teksty, True/False/None, nazwy zmiennych, + - * / // %, porównania,
and/or/not, in, indeksy (lista[0], wiersz['kolumna']) i funkcje len, int, float, str, abs,
round, min, max, lower, upper oraz daty (tekst RRRR-MM-DD): today(), now(), add_days(d, n),
days_between(a, b), date(x), coalesce(a, b, ...). Nic poza tym (brak atrybutów, importów, lambd).
"""

from __future__ import annotations

import ast
import operator
from typing import Any

def _date(value: Any) -> "date":
    from datetime import date, datetime

    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return date.fromisoformat(str(value)[:10])


def _today() -> str:
    from datetime import date

    return date.today().isoformat()


def _now() -> str:
    from datetime import datetime

    return datetime.now().isoformat(timespec="seconds")


def _add_days(value: Any, days: Any) -> str:
    from datetime import timedelta

    return (_date(value) + timedelta(days=int(days))).isoformat()


def _days_between(a: Any, b: Any) -> int:
    return (_date(b) - _date(a)).days


def _coalesce(*values: Any) -> Any:
    return next((v for v in values if v is not None and v != ""), None)


FUNCTIONS = {
    "today": _today, "now": _now, "add_days": _add_days, "days_between": _days_between,
    "date": lambda v: _date(v).isoformat(), "coalesce": _coalesce,

    "len": len, "int": int, "float": float, "str": str, "abs": abs, "round": round,
    "min": min, "max": max, "lower": lambda s: str(s).lower(), "upper": lambda s: str(s).upper(),
}
_BIN = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv,
        ast.FloorDiv: operator.floordiv, ast.Mod: operator.mod}
_CMP = {ast.Eq: operator.eq, ast.NotEq: operator.ne, ast.Lt: operator.lt, ast.LtE: operator.le,
        ast.Gt: operator.gt, ast.GtE: operator.ge, ast.In: lambda a, b: a in b, ast.NotIn: lambda a, b: a not in b,
        ast.Is: operator.is_, ast.IsNot: operator.is_not}


class ExpressionError(ValueError):
    pass


def parse(text: str) -> ast.Expression:
    try:
        tree = ast.parse(text.strip(), mode="eval")
    except SyntaxError as e:
        raise ExpressionError(f"Błąd składni w wyrażeniu {text!r}: {e.msg}") from None
    for node in ast.walk(tree):
        ok = isinstance(node, (ast.Expression, ast.Constant, ast.Name, ast.Load, ast.BinOp, ast.UnaryOp, ast.BoolOp,
                               ast.Compare, ast.Subscript, ast.Call, ast.List, ast.Tuple, ast.IfExp,
                               ast.And, ast.Or, ast.Not, ast.USub, ast.UAdd, *_BIN, *_CMP))
        if isinstance(node, ast.Call) and not (isinstance(node.func, ast.Name) and node.func.id in FUNCTIONS and not node.keywords):
            ok = False
        if not ok:
            raise ExpressionError(f"Niedozwolony element wyrażenia {text!r}: {type(node).__name__}")
    return tree


def evaluate(text: str, variables: dict[str, Any]) -> Any:
    tree = parse(text)

    def ev(n: ast.AST) -> Any:
        if isinstance(n, ast.Expression):
            return ev(n.body)
        if isinstance(n, ast.Constant):
            return n.value
        if isinstance(n, ast.Name):
            if n.id in variables:
                return variables[n.id]
            if n.id in ("true", "false"):
                return n.id == "true"
            raise ExpressionError(f"Nieznana zmienna {n.id!r}")
        if isinstance(n, ast.BinOp):
            return _BIN[type(n.op)](ev(n.left), ev(n.right))
        if isinstance(n, ast.UnaryOp):
            v = ev(n.operand)
            return (not v) if isinstance(n.op, ast.Not) else (-v if isinstance(n.op, ast.USub) else +v)
        if isinstance(n, ast.BoolOp):
            if isinstance(n.op, ast.And):
                result: Any = True
                for v in n.values:
                    result = ev(v)
                    if not result:
                        return result
                return result
            result = False
            for v in n.values:
                result = ev(v)
                if result:
                    return result
            return result
        if isinstance(n, ast.Compare):
            left = ev(n.left)
            for op, right_node in zip(n.ops, n.comparators):
                right = ev(right_node)
                if not _CMP[type(op)](left, right):
                    return False
                left = right
            return True
        if isinstance(n, ast.Subscript):
            return ev(n.value)[ev(n.slice)]
        if isinstance(n, ast.Call):
            return FUNCTIONS[n.func.id](*(ev(a) for a in n.args))  # type: ignore[attr-defined]
        if isinstance(n, (ast.List, ast.Tuple)):
            return [ev(e) for e in n.elts]
        if isinstance(n, ast.IfExp):
            return ev(n.body) if ev(n.test) else ev(n.orelse)
        raise ExpressionError(f"Niedozwolony element: {type(n).__name__}")

    try:
        return ev(tree)
    except ExpressionError:
        raise
    except Exception as e:  # noqa: BLE001
        raise ExpressionError(f"Błąd w wyrażeniu {text!r}: {type(e).__name__}: {e}") from None
