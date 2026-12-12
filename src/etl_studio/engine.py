"""Silnik: walidacja grafu, kolejność wykonania, uruchomienie i statystyki."""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from graphlib import CycleError, TopologicalSorter
from pathlib import Path
from typing import Any

import polars as pl
from pydantic import ValidationError

from . import registry
from .component import Category, Component
from .connections import ConnectionStore, RunContext
from .model import Flow
from .params import names_in, substitute

log = logging.getLogger("etl_studio.engine")


@dataclass
class Problem:
    node: str | None
    message: str

    def __str__(self) -> str:
        return f"[{self.node}] {self.message}" if self.node else self.message


class FlowInvalid(Exception):
    def __init__(self, problems: list[Problem]):
        self.problems = problems
        super().__init__("\n".join(str(p) for p in problems))


@dataclass
class NodeStats:
    node: str
    type: str
    status: str = "pending"  # pending | ok | failed | skipped
    seconds: float = 0.0
    rows_out: dict[str, int] = field(default_factory=dict)
    error: str | None = None
    message: str | None = None  # krótki opis wyniku kroku (przepływ sterowania)


@dataclass
class RunResult:
    flow: str
    ok: bool
    nodes: list[NodeStats]
    outputs: dict[str, pl.DataFrame] = field(default_factory=dict, repr=False)
    # Wiersze, które trafiły do celów (suma wejść komponentów typu „cel”).
    rows_written: int = 0
    variables: dict[str, Any] = field(default_factory=dict, repr=False)

    def stats(self, node_id: str) -> NodeStats:
        return next(n for n in self.nodes if n.node == node_id)


def flow_variables(flow: Flow, params: dict[str, Any] | None) -> dict[str, Any]:
    return {**flow.parameters, **(params or {})}


def validate(
    flow: Flow, connections: ConnectionStore | None = None, params: dict[str, Any] | None = None
) -> list[Problem]:
    """Zwraca listę problemów; pusta lista = przepływ poprawny."""
    if flow.kind == "control":
        from . import control

        return control.validate(flow, connections, params)
    variables = flow_variables(flow, params)
    log.info("Przepływ danych %s%s", flow.id, f" (parametry: {_fmt_params(flow, variables)})" if flow.parameters else "")
    problems: list[Problem] = []
    ids = [n.id for n in flow.nodes]
    for dup in {i for i in ids if ids.count(i) > 1}:
        problems.append(Problem(dup, "Zduplikowany identyfikator węzła"))

    classes: dict[str, type[Component]] = {}
    for node in flow.nodes:
        try:
            cls = registry.get(node.type)
        except KeyError as e:
            problems.append(Problem(node.id, str(e.args[0])))
            continue
        classes[node.id] = cls
        if cls.category == Category.TASK:
            problems.append(Problem(node.id, "Krok przepływu sterowania nie pasuje do przepływu danych"))
            continue
        unknown = names_in(node.config) - set(variables)
        for name in sorted(unknown):
            problems.append(Problem(node.id, f"Nieznany parametr ${{{name}}} (dodaj go w parametrach przepływu)"))
        try:
            cfg = cls.Config.model_validate(substitute(node.config, variables, strict=False))
            if connections is not None:
                known = set(connections.names())
                for fname, finfo in cls.Config.model_fields.items():
                    extra = finfo.json_schema_extra
                    value = getattr(cfg, fname)
                    if isinstance(extra, dict) and "x-connection-kind" in extra and value and value not in known:
                        problems.append(Problem(node.id, f"Nie ma połączenia {value!r}"))
        except ValidationError as e:
            for err in e.errors():
                loc = ".".join(str(x) for x in err["loc"]) or "config"
                problems.append(Problem(node.id, f"Konfiguracja {loc}: {err['msg']}"))

    connected_inputs: dict[tuple[str, str], str] = {}
    for edge in flow.edges:
        src, dst = edge.source, edge.target
        for ref, kind in ((src, "outputs"), (dst, "inputs")):
            if ref.node not in ids:
                problems.append(Problem(None, f"Połączenie {edge.from_} -> {edge.to}: brak węzła {ref.node!r}"))
            elif ref.node in classes and ref.port not in getattr(classes[ref.node], kind):
                problems.append(Problem(ref.node, f"Brak portu {'wyjściowego' if kind == 'outputs' else 'wejściowego'} {ref.port!r}"))
        key = (dst.node, dst.port)
        if key in connected_inputs:
            problems.append(Problem(dst.node, f"Do wejścia {dst.port!r} podłączono więcej niż jedno połączenie"))
        connected_inputs[key] = str(src)

    for node_id, cls in classes.items():
        for port in cls.inputs:
            if port not in cls.optional_inputs and (node_id, port) not in connected_inputs:
                problems.append(Problem(node_id, f"Niepodłączone wejście {port!r}"))

    try:
        _order(flow)
    except CycleError as e:
        problems.append(Problem(None, f"Cykl w grafie: {' -> '.join(e.args[1])}"))
    return problems


def _fmt_params(flow: Flow, variables: dict[str, Any]) -> str:
    return ", ".join(f"{k}={variables.get(k)!r}" for k in flow.parameters)


def _order(flow: Flow) -> list[str]:
    ts: TopologicalSorter[str] = TopologicalSorter({n.id: set() for n in flow.nodes})
    for edge in flow.edges:
        ts.add(edge.target.node, edge.source.node)
    return list(ts.static_order())


def run(
    flow: Flow,
    *,
    keep_outputs: bool = False,
    connections: ConnectionStore | None = None,
    params: dict[str, Any] | None = None,
    flows_dir: Path | None = None,
    depth: int = 0,
    state: Any = None,
    dry_run: bool = False,
) -> RunResult:
    """Uruchamia przepływ. Wynik każdego portu jest materializowany (etap 0),
    co daje liczbę wierszy na każdym połączeniu, jak w SSIS.

    ``params`` nadpisują parametry przepływu; ``flows_dir`` jest potrzebny przepływom
    sterowania, które uruchamiają inne zapisane przepływy.

    ``dry_run`` (podgląd w edytorze, tylko przepływ danych) liczy wszystko, ale pomija
    komponenty typu „cel”, więc nic nie jest zapisywane."""
    if flow.kind == "control":
        from . import control

        return control.run(flow, connections=connections, params=params, flows_dir=flows_dir, depth=depth, state=state)
    problems = validate(flow, connections, params)
    if problems:
        raise FlowInvalid(problems)
    variables = flow_variables(flow, params)

    stats = {n.id: NodeStats(n.id, n.type) for n in flow.nodes}
    results: dict[str, pl.DataFrame] = {}  # "węzeł.port" -> dane
    incoming = {(e.target.node, e.target.port): str(e.source) for e in flow.edges}
    failed = False
    context = RunContext(connections)

    for node_id in _order(flow):
        node = flow.node(node_id)
        st = stats[node_id]
        if failed:
            st.status = "skipped"
            continue
        cls = registry.get(node.type)
        t0 = time.perf_counter()
        try:
            component = cls(substitute(node.config, variables), context)
            frames = {p: results[incoming[(node_id, p)]] for p in cls.inputs if (node_id, p) in incoming}
            if dry_run and cls.category == Category.TARGET:
                for port in cls.outputs:
                    results[f"{node_id}.{port}"] = pl.DataFrame()
                    st.rows_out[port] = 0
                st.message = "podgląd: bez zapisu"
            elif frames and all(df.width == 0 for df in frames.values()):
                # Źródło nie zwróciło nic (nawet kolumn, np. API „brak danych”): dalej płynie pusty wynik.
                for port in cls.outputs:
                    results[f"{node_id}.{port}"] = pl.DataFrame()
                    st.rows_out[port] = 0
                st.message = "brak danych"
            else:
                outputs = component.execute({p: df.lazy() for p, df in frames.items()})
                for port, lf in outputs.items():
                    df = lf.collect()
                    results[f"{node_id}.{port}"] = df
                    st.rows_out[port] = df.height
            st.status = "ok"
        except Exception as e:  # noqa: BLE001 - błąd komponentu kończy przebieg
            st.status = "failed"
            st.error = f"{type(e).__name__}: {e}"
            failed = True
        st.seconds = round(time.perf_counter() - t0, 4)
        if st.status == "ok":
            rows = ", ".join(f"{p}={n}" for p, n in st.rows_out.items()) or "-"
            log.info("  ✓ %s (%s): wiersze %s, %.2f s%s", node_id, node.type, rows, st.seconds,
                     f" — {st.message}" if st.message else "")
        else:
            log.error("  ✗ %s (%s): %s", node_id, node.type, st.error)

    written = 0
    for node in flow.nodes:
        if registry.get(node.type).category == Category.TARGET:
            for (dst, _port), src in incoming.items():
                if dst == node.id and src in results and stats[node.id].status == "ok" and not dry_run:
                    written += results[src].height
    return RunResult(
        flow=flow.id,
        ok=not failed,
        nodes=[stats[n.id] for n in flow.nodes],
        outputs=results if keep_outputs else {},
        rows_written=written,
        variables=variables,
    )
