import polars as pl
import pytest
import sqlalchemy as sa

from etl_studio import Flow, run, validate

ROWS1 = [{"id": 1, "name": "a", "amount": 1.5}, {"id": 2, "name": "b", "amount": 2.0}]
ROWS2 = [{"id": 2, "name": "B", "amount": 20.0}, {"id": 3, "name": "c", "amount": 3.0}]


def load(rows, mode, key=None, table="items"):
    cfg = {"connection": "db", "table": table, "mode": mode}
    if key:
        cfg["key"] = key
    return Flow.model_validate({
        "id": "load",
        "nodes": [
            {"id": "src", "type": "source.inline", "config": {"rows": rows}},
            {"id": "dst", "type": "target.sql", "config": cfg},
        ],
        "edges": [{"from": "src.out", "to": "dst.in"}],
    })


def read(cfg):
    return Flow.model_validate({"id": "read", "nodes": [{"id": "q", "type": "source.sql", "config": {"connection": "db", **cfg}}]})


def roundtrip(store):
    assert run(load(ROWS1, "replace"), connections=store).ok
    r = run(load(ROWS2, "upsert", key=["id"]), connections=store)
    assert r.ok, [n.error for n in r.nodes]
    res = run(read({"query": "select id, name, amount from items order by id"}), connections=store, keep_outputs=True)
    assert res.ok, [n.error for n in res.nodes]
    df = res.outputs["q.out"]
    assert df.to_dicts() == [
        {"id": 1, "name": "a", "amount": 1.5},
        {"id": 2, "name": "B", "amount": 20.0},
        {"id": 3, "name": "c", "amount": 3.0},
    ]
    res = run(read({"table": "items"}), connections=store, keep_outputs=True)
    assert res.outputs["q.out"].height == 3
    # dopisanie do istniejącej tabeli
    assert run(load([{"id": 4, "name": "d", "amount": 4.0}], "append"), connections=store).ok
    res = run(read({"query": "select count(*) as n from items"}), connections=store, keep_outputs=True)
    assert res.outputs["q.out"]["n"].to_list() == [4]


def test_sqlite_roundtrip(store, tmp_path):
    store.save("db", {"kind": "sql", "dialect": "sqlite", "database": str(tmp_path / "t.db")})
    roundtrip(store)


def test_postgres_roundtrip(store, postgres):
    store.save("db", {"kind": "sql", **postgres})
    roundtrip(store)


def test_composite_key_upsert(store, tmp_path):
    store.save("db", {"kind": "sql", "dialect": "sqlite", "database": str(tmp_path / "c.db")})
    rows = [{"a": 1, "b": "x", "v": 1}, {"a": 1, "b": "y", "v": 2}]
    assert run(load(rows, "upsert", key=["a", "b"], table="c"), connections=store).ok
    assert run(load([{"a": 1, "b": "y", "v": 9}], "upsert", key=["a", "b"], table="c"), connections=store).ok
    eng = sa.create_engine(f"sqlite:///{tmp_path / 'c.db'}")
    with eng.connect() as c:
        assert c.execute(sa.text("select a, b, v from c order by b")).fetchall() == [(1, "x", 1), (1, "y", 9)]


def test_validation_of_connections_and_config(store):
    msgs = [str(p) for p in validate(load(ROWS1, "upsert"), store)]
    assert any("klucza" in m for m in msgs)
    msgs = [str(p) for p in validate(load(ROWS1, "append"), store)]
    assert any("Nie ma połączenia 'db'" in m for m in msgs)
    msgs = [str(p) for p in validate(read({}), store)]
    assert any("dokładnie jedno" in m for m in msgs)
