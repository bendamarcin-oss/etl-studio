import json

import pytest

from etl_studio import engine, expr
from etl_studio.model import Flow
from etl_studio.params import UnknownParameter, substitute


def write(dir_, flow: dict):
    (dir_ / f"{flow['id']}.json").write_text(json.dumps(flow), encoding="utf-8")
    return Flow.model_validate(flow)


def data_flow(out_name="${plik}"):
    """Przepływ danych z parametrami: filtruje wiersze >= ${prog} i zapisuje do CSV."""
    return {
        "id": "eksport",
        "parameters": {"prog": 2, "plik": "domyslny.csv"},
        "nodes": [
            {"id": "src", "type": "source.inline", "config": {"rows": [{"n": 1}, {"n": 2}, {"n": 3}]}},
            {"id": "f", "type": "transform.filter", "config": {"condition": "n >= ${prog}"}},
            {"id": "out", "type": "target.csv", "config": {"path": out_name}},
        ],
        "edges": [{"from": "src.out", "to": "f.in"}, {"from": "f.out", "to": "out.in"}],
    }


def test_substitute():
    v = {"a": 5, "b": "x"}
    assert substitute("${a}", v) == 5
    assert substitute({"q": "id=${a} and s='${b}'", "l": ["${b}"]}, v) == {"q": "id=5 and s='x'", "l": ["x"]}
    assert substitute("$${a}", v) == "${a}"
    with pytest.raises(UnknownParameter):
        substitute("${zz}", v)
    assert substitute("${zz}", v, strict=False) == "${zz}"


def test_expressions():
    v = {"wiersze": 3, "status": "nowy", "lista": [1, 2]}
    assert expr.evaluate("wiersze > 0 and status == 'nowy'", v) is True
    assert expr.evaluate("len(lista) + wiersze", v) == 5
    assert expr.evaluate("upper(status) if wiersze else 'brak'", v) == "NOWY"
    for bad in ("__import__('os')", "status.upper()", "open('x')", "lambda: 1"):
        with pytest.raises(expr.ExpressionError):
            expr.evaluate(bad, v)


def test_data_flow_parameters(tmp_path):
    flow = Flow.model_validate(data_flow(str(tmp_path / "${plik}")))
    res = engine.run(flow, params={"prog": 3, "plik": "a.csv"})
    assert res.ok and res.rows_written == 1
    assert (tmp_path / "a.csv").read_text().splitlines() == ["n", "3"]
    bad = Flow.model_validate({**data_flow(), "parameters": {}})
    msgs = [p.message for p in engine.validate(bad)]
    assert any("${prog}" in m for m in msgs)


def control(nodes, edges, **kw):
    return Flow.model_validate({"id": "ster", "kind": "control", "nodes": nodes, "edges": edges, **kw})


def test_control_paths_and_conditions(tmp_path):
    write(tmp_path, data_flow(str(tmp_path / "${plik}")))
    flow = control(
        [
            {"id": "start", "type": "task.set_variable", "config": {"name": "plik", "expression": "'wynik.csv'"}},
            {"id": "run", "type": "task.run_flow", "config": {"flow": "eksport", "rows_variable": "wiersze"}},
            {"id": "duzo", "type": "task.set_variable", "config": {"name": "ocena", "expression": "'dużo'"}},
            {"id": "malo", "type": "task.set_variable", "config": {"name": "ocena", "expression": "'mało'"}},
            {"id": "blad", "type": "task.set_variable", "config": {"name": "x", "expression": "1"}},
        ],
        [
            {"from": "start.ok", "to": "run.in"},
            {"from": "run.ok", "to": "duzo.in", "condition": "wiersze >= 2"},
            {"from": "run.ok", "to": "malo.in", "condition": "wiersze < 2"},
            {"from": "run.error", "to": "blad.in"},
        ],
    )
    assert engine.validate(flow) == []
    res = engine.run(flow, flows_dir=tmp_path)
    st = {n.node: n.status for n in res.nodes}
    assert res.ok and st == {"start": "ok", "run": "ok", "duzo": "ok", "malo": "skipped", "blad": "skipped"}
    assert res.variables["wiersze"] == 2 and res.variables["ocena"] == "dużo"
    assert (tmp_path / "wynik.csv").exists()
    assert res.stats("run").message == "zapisano 2 wierszy"


def test_error_path_runs_and_run_fails(tmp_path):
    flow = control(
        [
            {"id": "a", "type": "task.run_flow", "config": {"flow": "nie_ma"}},
            {"id": "on_err", "type": "task.set_variable", "config": {"name": "obsluzony", "expression": "True"}},
            {"id": "always", "type": "task.set_variable", "config": {"name": "koniec", "expression": "1"}},
            {"id": "next", "type": "task.wait", "config": {"seconds": 0}},
        ],
        [{"from": "a.error", "to": "on_err.in"}, {"from": "a.done", "to": "always.in"}, {"from": "a.ok", "to": "next.in"}],
    )
    res = engine.run(flow, flows_dir=tmp_path)
    st = {n.node: n.status for n in res.nodes}
    assert st == {"a": "failed", "on_err": "ok", "always": "ok", "next": "skipped"}
    assert not res.ok and "nie_ma" in res.stats("a").error


def test_foreach_list_and_files(tmp_path):
    write(tmp_path, data_flow(str(tmp_path / "out_${element}.csv")))
    flow = control(
        [{"id": "loop", "type": "task.foreach", "config": {"items": "a, b\nc", "flow": "eksport"}}], []
    )
    res = engine.run(flow, flows_dir=tmp_path)
    assert res.ok and res.stats("loop").message == "3 iteracji"
    assert sorted(p.name for p in tmp_path.glob("out_*.csv")) == ["out_a.csv", "out_b.csv", "out_c.csv"]

    inbox = tmp_path / "in"
    inbox.mkdir()
    for name in ("x.csv", "y.csv"):
        (inbox / name).write_text("n\n1\n5\n")
    write(tmp_path, {
        "id": "wczytaj",
        "parameters": {"plik": ""},
        "nodes": [
            {"id": "src", "type": "source.csv", "config": {"path": "${plik}"}},
            {"id": "out", "type": "target.csv", "config": {"path": str(tmp_path / "copy_${plik_nazwa}")}},
        ],
        "edges": [{"from": "src.out", "to": "out.in"}],
    })
    files = control(
        [
            {"id": "loop", "type": "task.foreach",
             "config": {"source": "files", "pattern": str(inbox / "*.csv"), "variable": "plik", "flow": "wczytaj"}},
            {"id": "arch", "type": "task.file",
             "config": {"operation": "move", "source": str(inbox / "*.csv"), "target": str(tmp_path / "archiwum")}},
        ],
        [{"from": "loop.ok", "to": "arch.in"}],
    )
    res = engine.run(files, flows_dir=tmp_path)
    assert res.ok, res.nodes
    assert (tmp_path / "copy_x.csv").exists() and (tmp_path / "copy_y.csv").exists()
    assert sorted(p.name for p in (tmp_path / "archiwum").iterdir()) == ["x.csv", "y.csv"]
    assert res.stats("arch").message == "przeniesiono 2 plików"


def test_foreach_stops_on_error(tmp_path):
    flow = control([{"id": "loop", "type": "task.foreach", "config": {"items": "1,2", "flow": "brak"}}], [])
    res = engine.run(flow, flows_dir=tmp_path)
    assert not res.ok and "1 z 2 iteracji" in res.stats("loop").error


def test_sql_task_and_foreach_sql(tmp_path, store):
    store.save("db", {"kind": "sql", "dialect": "sqlite", "database": str(tmp_path / "db.sqlite")})
    write(tmp_path, data_flow(str(tmp_path / "k_${kod}.csv")))
    flow = control(
        [
            {"id": "ddl", "type": "task.sql", "config": {"connection": "db",
             "sql": "CREATE TABLE k AS SELECT 'pl' AS kod, 2 AS prog UNION ALL SELECT 'de', 3"}},
            {"id": "ile", "type": "task.sql", "config": {"connection": "db", "sql": "SELECT count(*) FROM k", "result_variable": "n"}},
            {"id": "loop", "type": "task.foreach", "config": {"source": "sql", "connection": "db",
             "query": "SELECT kod, prog FROM k ORDER BY kod", "variable": "kod", "flow": "eksport"}},
        ],
        [{"from": "ddl.ok", "to": "ile.in"}, {"from": "ile.ok", "to": "loop.in", "condition": "n == 2"}],
    )
    res = engine.run(flow, connections=store, flows_dir=tmp_path)
    assert res.ok, [(n.node, n.error) for n in res.nodes]
    assert (tmp_path / "k_pl.csv").read_text().splitlines() == ["n", "2", "3"]
    assert (tmp_path / "k_de.csv").read_text().splitlines() == ["n", "3"]


def test_validation(tmp_path):
    flow = control(
        [
            {"id": "a", "type": "source.inline", "config": {"rows": []}},
            {"id": "b", "type": "task.wait", "config": {"seconds": "${opoznienie}"}},
            {"id": "c", "type": "task.wait", "config": {}},
        ],
        [{"from": "b.ok", "to": "c.in", "condition": "x >"}, {"from": "c.ok", "to": "b.in"}],
    )
    msgs = " | ".join(str(p) for p in engine.validate(flow))
    assert "Komponent danych" in msgs and "Błąd składni" in msgs and "Cykl" in msgs
    assert "seconds" not in msgs  # ${...} sprawdzane dopiero przy uruchomieniu
    data = Flow.model_validate({"id": "d", "nodes": [{"id": "t", "type": "task.wait", "config": {}}]})
    assert any("sterowania" in p.message for p in engine.validate(data))


def test_recursion_guard(tmp_path):
    write(tmp_path, {"id": "petla", "kind": "control",
                     "nodes": [{"id": "self", "type": "task.run_flow", "config": {"flow": "petla"}}]})
    res = engine.run(Flow.load(tmp_path / "petla.json"), flows_dir=tmp_path)
    assert not res.ok and "zagnieżdżenie" in res.stats("self").error


def test_runner_runs_control_flow(tmp_path):
    from etl_studio.jobs import JobStore, Runner

    write(tmp_path, data_flow(str(tmp_path / "r.csv")))
    write(tmp_path, {"id": "glowny", "kind": "control",
                     "nodes": [{"id": "r", "type": "task.run_flow", "config": {"flow": "eksport"}}]})
    jobs = JobStore(f"sqlite:///{tmp_path / 'etl.db'}")
    runner = Runner(jobs, tmp_path, None)
    run_id = jobs.enqueue("glowny", "manual")
    runner.run_once()
    run = jobs.get_run(run_id)
    assert run["status"] == "ok" and run["nodes"][0]["message"] == "zapisano 2 wierszy"
