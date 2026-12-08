"""Przepływ sterowania (jak Control Flow w SSIS).

Kroki (komponenty kategorii ``task``) mają wejście ``in`` i trzy wyjścia: ``ok``, ``error``
i ``done`` (zawsze). Krok rusza, gdy wszystkie prowadzące do niego ścieżki są spełnione:
poprzednik zakończył się zgodnie z wyjściem ścieżki, a warunek ścieżki (jeśli jest) jest prawdziwy.
Inaczej krok jest pomijany. Przebieg kończy się błędem, jeśli którykolwiek krok się nie udał.
Kroki zapisują wyniki w zmiennych, dostępnych w kolejnych krokach jako ``${nazwa}``.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from graphlib import CycleError, TopologicalSorter
from pathlib import Path
from typing import Any, ClassVar

from pydantic import ValidationError

from . import expr, registry
from .component import Category, Component
from .connections import ConnectionStore, RunContext
from .model import Flow
from .params import has_placeholder, names_in, substitute

log = logging.getLogger(__name__)

MAX_DEPTH = 10
OUTCOMES = {"ok": {"ok"}, "error": {"failed"}, "done": {"ok", "failed"}}


@dataclass
class TaskContext:
    variables: dict[str, Any]
    run_context: RunContext
    connections: ConnectionStore | None
    flows_dir: Path | None
    depth: int = 0
    log: list[str] = field(default_factory=list)

    def connection(self, name: str, kind: str):
        return self.run_context.connection(name, kind)

    def load_flow(self, flow_id: str) -> Flow:
        if self.flows_dir is None:
            raise ValueError("Brak katalogu przepływów w tym uruchomieniu")
        path = self.flows_dir / f"{flow_id}.json"
        if not path.exists():
            raise FileNotFoundError(f"Nie ma zapisanego przepływu {flow_id!r}")
        return Flow.load(path)

    def run_flow(self, flow_id: str, params: dict[str, Any]):
        """Uruchamia zapisany przepływ (danych albo sterowania); błąd przepływu = wyjątek."""
        from . import engine

        if self.depth + 1 > MAX_DEPTH:
            raise RecursionError(f"Za głębokie zagnieżdżenie przepływów (> {MAX_DEPTH}); czy przepływ nie wywołuje sam siebie?")
        flow = self.load_flow(flow_id)
        result = engine.run(
            flow, connections=self.connections, params=params, flows_dir=self.flows_dir, depth=self.depth + 1
        )
        if not result.ok:
            failed = next((n for n in result.nodes if n.status == "failed"), None)
            detail = f"[{failed.node}] {failed.error}" if failed else "błąd"
            raise RuntimeError(f"Przepływ {flow_id!r} nie powiódł się: {detail}")
        return result


class Task(Component):
    """Krok przepływu sterowania. ``run`` zwraca krótki opis wyniku (albo None)."""

    category = Category.TASK
    inputs: ClassVar[tuple[str, ...]] = ("in",)
    optional_inputs: ClassVar[tuple[str, ...]] = ("in",)
    outputs: ClassVar[tuple[str, ...]] = ("ok", "error", "done")

    def run(self, ctx: TaskContext) -> str | None:
        raise NotImplementedError

    def execute(self, inputs):  # pragma: no cover - kroki nie przetwarzają danych
        raise TypeError("Krok przepływu sterowania nie działa w przepływie danych")


def validate(flow: Flow, connections: ConnectionStore | None = None, params: dict[str, Any] | None = None):
    from .engine import Problem

    problems: list[Problem] = []
    ids = [n.id for n in flow.nodes]
    for dup in {i for i in ids if ids.count(i) > 1}:
        problems.append(Problem(dup, "Zduplikowany identyfikator kroku"))
    known_conns = set(connections.names()) if connections is not None else None
    variables = {**flow.parameters, **(params or {})}
    for node in flow.nodes:
        try:
            cls = registry.get(node.type)
        except KeyError as e:
            problems.append(Problem(node.id, str(e.args[0])))
            continue
        if cls.category != Category.TASK:
            problems.append(Problem(node.id, "Komponent danych nie pasuje do przepływu sterowania (użyj kroku „Przepływ danych”)"))
            continue
        # Zmienne ustawiane w trakcie przebiegu nie są znane z góry: pola z ${...} sprawdzamy przy uruchomieniu.
        raw = substitute(node.config, variables, strict=False)
        try:
            cfg = cls.Config.model_validate(raw)
            if known_conns is not None:
                for fname, finfo in cls.Config.model_fields.items():
                    extra = finfo.json_schema_extra
                    value = getattr(cfg, fname)
                    if isinstance(extra, dict) and "x-connection-kind" in extra and value and value not in known_conns \
                            and not has_placeholder(value):
                        problems.append(Problem(node.id, f"Nie ma połączenia {value!r}"))
        except ValidationError as e:
            for err in e.errors():
                field_name = str(err["loc"][0]) if err["loc"] else None
                if field_name and has_placeholder(raw.get(field_name)):
                    continue
                loc = ".".join(str(x) for x in err["loc"]) or "config"
                problems.append(Problem(node.id, f"Konfiguracja {loc}: {err['msg']}"))
    for edge in flow.edges:
        src, dst = edge.source, edge.target
        for ref in (src, dst):
            if ref.node not in ids:
                problems.append(Problem(None, f"Ścieżka {edge.from_} -> {edge.to}: brak kroku {ref.node!r}"))
        if src.port not in OUTCOMES:
            problems.append(Problem(src.node, f"Nieznane wyjście {src.port!r} (ok, error, done)"))
        if dst.port != "in":
            problems.append(Problem(dst.node, f"Nieznane wejście {dst.port!r}"))
        if edge.condition:
            try:
                expr.parse(edge.condition)
            except expr.ExpressionError as e:
                problems.append(Problem(dst.node, f"Warunek ścieżki z {src.node}: {e}"))
    try:
        _order(flow)
    except CycleError as e:
        problems.append(Problem(None, f"Cykl w przepływie: {' -> '.join(e.args[1])} (do powtórzeń służy krok „Pętla”)"))
    return problems


def _order(flow: Flow) -> list[str]:
    ts: TopologicalSorter[str] = TopologicalSorter({n.id: set() for n in flow.nodes})
    for edge in flow.edges:
        ts.add(edge.target.node, edge.source.node)
    return list(ts.static_order())


def run(
    flow: Flow,
    *,
    connections: ConnectionStore | None = None,
    params: dict[str, Any] | None = None,
    flows_dir: Path | None = None,
    depth: int = 0,
):
    from .engine import FlowInvalid, NodeStats, RunResult

    problems = validate(flow, connections, params)
    if problems:
        raise FlowInvalid(problems)
    variables: dict[str, Any] = {**flow.parameters, **(params or {})}
    ctx = TaskContext(variables, RunContext(connections), connections, flows_dir, depth)
    stats = {n.id: NodeStats(n.id, n.type) for n in flow.nodes}
    incoming: dict[str, list] = {n.id: [] for n in flow.nodes}
    for e in flow.edges:
        incoming[e.target.node].append(e)

    for node_id in _order(flow):
        node = flow.node(node_id)
        st = stats[node_id]
        t0 = time.perf_counter()
        try:
            ready = True
            for e in incoming[node_id]:
                if stats[e.source.node].status not in OUTCOMES[e.source.port]:
                    ready = False
                    break
                if e.condition and not expr.evaluate(e.condition, variables):
                    ready = False
                    break
            if not ready:
                st.status = "skipped"
                continue
            cls = registry.get(node.type)
            task = cls(substitute(node.config, variables), ctx.run_context)
            st.message = task.run(ctx)  # type: ignore[attr-defined]
            st.status = "ok"
        except Exception as e:  # noqa: BLE001 - błąd kroku kieruje przebieg na ścieżkę „Błąd”
            st.status = "failed"
            st.error = f"{type(e).__name__}: {e}"
            log.info("Krok %s.%s: %s", flow.id, node_id, st.error)
        finally:
            st.seconds = round(time.perf_counter() - t0, 4)

    return RunResult(
        flow=flow.id,
        ok=all(s.status != "failed" for s in stats.values()),
        nodes=[stats[n.id] for n in flow.nodes],
        variables=variables,
    )


__all__ = ["Task", "TaskContext", "names_in", "run", "validate"]
