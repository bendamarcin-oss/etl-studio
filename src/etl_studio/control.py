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

from pydantic import BaseModel, Field, ValidationError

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
    state: Any = None  # magazyn zapamiętanych zmiennych (JobStore) albo None
    persist: dict[str, Any] = field(default_factory=dict)  # do zapisania po udanym przebiegu

    def remember(self, name: str, value: Any) -> None:
        """Zmienna zapamiętana na następne przebiegi (zapis dopiero, gdy cały przebieg się uda)."""
        self.persist[name] = value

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
            flow, connections=self.connections, params=params, flows_dir=self.flows_dir, depth=self.depth + 1,
            state=self.state,
        )
        if not result.ok:
            failed = next((n for n in result.nodes if n.status == "failed"), None)
            detail = f"[{failed.node}] {failed.error}" if failed else "błąd"
            raise RuntimeError(f"Przepływ {flow_id!r} nie powiódł się: {detail}")
        return result


class TaskConfig(BaseModel):
    """Wspólne pola kroków: ponawianie po błędzie (pokazywane na końcu formularza)."""

    retries: int = Field(0, ge=0, le=20, title="Ponów po błędzie (razy)", json_schema_extra={"x-advanced": True})
    retry_delay_s: float = Field(
        60, ge=0, le=3600, title="Odstęp między próbami (s)", json_schema_extra={"x-advanced": True}
    )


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
    state: Any = None,
):
    from .engine import FlowInvalid, NodeStats, RunResult

    problems = validate(flow, connections, params)
    if problems:
        raise FlowInvalid(problems)
    remembered = state.get_state(flow.id) if state is not None else {}
    # Kolejność: domyślne parametry < zapamiętane wartości < parametry z wywołania.
    variables: dict[str, Any] = {**flow.parameters, **remembered, **(params or {})}
    ctx = TaskContext(variables, RunContext(connections), connections, flows_dir, depth, state=state)
    log.info("Przepływ sterowania %s%s", flow.id,
             f" (zapamiętane: {', '.join(f'{k}={v!r}' for k, v in remembered.items())})" if remembered else "")
    stats = {n.id: NodeStats(n.id, n.type) for n in flow.nodes}
    incoming: dict[str, list] = {n.id: [] for n in flow.nodes}
    for e in flow.edges:
        incoming[e.target.node].append(e)

    for node_id in _order(flow):
        node = flow.node(node_id)
        st = stats[node_id]
        t0 = time.perf_counter()
        try:
            reason = None
            for e in incoming[node_id]:
                src = stats[e.source.node].status
                if src not in OUTCOMES[e.source.port]:
                    reason = f"{e.source.node} zakończył się: {src}"
                    break
                if e.condition and not expr.evaluate(e.condition, variables):
                    reason = f"warunek ścieżki z {e.source.node} niespełniony: {e.condition}"
                    break
            if reason:
                st.status = "skipped"
                st.message = reason
                log.info("  – %s pominięty (%s)", node_id, reason)
                continue
            cls = registry.get(node.type)
            task = cls(substitute(node.config, variables), ctx.run_context)
            retries = getattr(task.config, "retries", 0)
            delay = getattr(task.config, "retry_delay_s", 0)
            log.info("▶ %s (%s)", node_id, cls.title)
            for attempt in range(retries + 1):
                try:
                    st.message = task.run(ctx)  # type: ignore[attr-defined]
                    break
                except Exception as e:  # noqa: BLE001
                    if attempt == retries:
                        raise
                    log.warning("  próba %d/%d kroku %s nieudana: %s: %s; ponawiam za %g s",
                                attempt + 1, retries + 1, node_id, type(e).__name__, e, delay)
                    time.sleep(delay)
            st.status = "ok"
            log.info("  ✓ %s%s", node_id, f": {st.message}" if st.message else "")
        except Exception as e:  # noqa: BLE001 - błąd kroku kieruje przebieg na ścieżkę „Błąd”
            st.status = "failed"
            st.error = f"{type(e).__name__}: {e}"
            log.error("  ✗ %s: %s", node_id, st.error)
        finally:
            st.seconds = round(time.perf_counter() - t0, 4)

    ok = all(s.status != "failed" for s in stats.values())
    if ctx.persist:
        if ok and state is not None:
            state.set_state(flow.id, ctx.persist)
            log.info("Zapamiętano: %s", ", ".join(f"{k}={v!r}" for k, v in ctx.persist.items()))
        elif not ok:
            log.warning("Przebieg nieudany: zapamiętane wartości bez zmian (%s)", ", ".join(ctx.persist))
    return RunResult(
        flow=flow.id,
        ok=ok,
        nodes=[stats[n.id] for n in flow.nodes],
        variables=variables,
    )


__all__ = ["Task", "TaskContext", "names_in", "run", "validate"]
