import sqlite3

import pytest

from etl_studio import Flow, FlowInvalid, run, validate


def flow(nodes, edges):
    return Flow.model_validate({"id": "t", "nodes": nodes, "edges": edges})


ROWS = [
    {"id": 1, "cust": "a", "amount": 10.0, "status": "paid"},
    {"id": 2, "cust": "b", "amount": 5.0, "status": "new"},
    {"id": 3, "cust": "a", "amount": 7.5, "status": "paid"},
]


def test_filter_derive_aggregate_counts_rows():
    f = flow(
        [
            {"id": "src", "type": "source.inline", "config": {"rows": ROWS}},
            {"id": "flt", "type": "transform.filter", "config": {"condition": "status = 'paid'"}},
            {"id": "der", "type": "transform.derive", "config": {"columns": [{"name": "gross", "expression": "amount * 1.23"}]}},
            {"id": "agg", "type": "transform.aggregate", "config": {"group_by": ["cust"], "aggregations": [{"name": "total", "expression": "sum(gross)"}]}},
        ],
        [
            {"from": "src.out", "to": "flt.in"},
            {"from": "flt.out", "to": "der.in"},
            {"from": "der.out", "to": "agg.in"},
        ],
    )
    result = run(f, keep_outputs=True)
    assert result.ok
    assert result.stats("src").rows_out == {"out": 3}
    assert result.stats("flt").rows_out == {"out": 2}
    out = result.outputs["agg.out"].to_dicts()
    assert out == [{"cust": "a", "total": pytest.approx(17.5 * 1.23)}]


def test_validation_reports_problems_before_running():
    f = flow(
        [
            {"id": "src", "type": "source.inline", "config": {}},
            {"id": "flt", "type": "transform.filter", "config": {"condition": "x > 1"}},
            {"id": "bad", "type": "source.nope"},
        ],
        [{"from": "src.wrong", "to": "flt.in"}],
    )
    msgs = [str(p) for p in validate(f)]
    assert any("rows" in m for m in msgs)
    assert any("source.nope" in m for m in msgs)
    assert any("'wrong'" in m for m in msgs)
    with pytest.raises(FlowInvalid):
        run(f)


def test_unconnected_input_and_cycle():
    f = flow(
        [
            {"id": "a", "type": "transform.select", "config": {}},
            {"id": "b", "type": "transform.select", "config": {}},
            {"id": "j", "type": "transform.join", "config": {"left_on": ["id"]}},
        ],
        [{"from": "a.out", "to": "b.in"}, {"from": "b.out", "to": "a.in"}, {"from": "a.out", "to": "j.left"}],
    )
    msgs = [str(p) for p in validate(f)]
    assert any("Cykl" in m for m in msgs)
    assert any("[j] Niepodłączone wejście 'right'" in m for m in msgs)


def test_failure_marks_downstream_skipped():
    f = flow(
        [
            {"id": "src", "type": "source.inline", "config": {"rows": ROWS}},
            {"id": "flt", "type": "transform.filter", "config": {"condition": "missing_col = 1"}},
            {"id": "sel", "type": "transform.select", "config": {}},
        ],
        [{"from": "src.out", "to": "flt.in"}, {"from": "flt.out", "to": "sel.in"}],
    )
    result = run(f)
    assert not result.ok
    assert result.stats("flt").status == "failed"
    assert "missing_col" in result.stats("flt").error
    assert result.stats("sel").status == "skipped"


def test_sqlite_upsert(tmp_path):
    db = tmp_path / "x.sqlite"

    def go(rows):
        f = flow(
            [
                {"id": "src", "type": "source.inline", "config": {"rows": rows}},
                {"id": "db", "type": "target.sqlite", "config": {"database": str(db), "table": "t", "mode": "upsert", "key": ["id"]}},
            ],
            [{"from": "src.out", "to": "db.in"}],
        )
        assert run(f).ok

    go([{"id": 1, "v": "a"}, {"id": 2, "v": "b"}])
    go([{"id": 2, "v": "B"}, {"id": 3, "v": "c"}])
    with sqlite3.connect(db) as con:
        assert con.execute("select id, v from t order by id").fetchall() == [(1, "a"), (2, "B"), (3, "c")]


def test_example_flow(tmp_path, monkeypatch):
    import pathlib, shutil
    root = pathlib.Path(__file__).parent.parent
    shutil.copytree(root / "examples", tmp_path / "examples")
    monkeypatch.chdir(tmp_path)
    result = run(Flow.load("examples/zamowienia.json"), keep_outputs=True)
    assert result.ok, [n.error for n in result.nodes]
    rows = {r["name"]: (r["orders"], r["total"]) for r in result.outputs["per_customer.out"].to_dicts()}
    assert rows == {"Anna": (2, 162.5), "Ewa": (1, 300.0)}
