import pytest

from etl_studio import Flow, run, validate


def run_one(type_, config, inputs: dict[str, list[dict]], keep=True):
    nodes = [{"id": f"src_{p}", "type": "source.inline", "config": {"rows": rows}} for p, rows in inputs.items()]
    nodes.append({"id": "t", "type": type_, "config": config})
    edges = [{"from": f"src_{p}.out", "to": f"t.{p}"} for p in inputs]
    flow = Flow.model_validate({"id": "x", "nodes": nodes, "edges": edges})
    res = run(flow, keep_outputs=keep)
    assert res.ok, [n.error for n in res.nodes]
    return {k.split(".", 1)[1]: v.to_dicts() for k, v in res.outputs.items() if k.startswith("t.")}


ROWS = [
    {"id": 1, "city": "Kraków", "amount": 50},
    {"id": 2, "city": "Warszawa", "amount": 150},
    {"id": 3, "city": "Kraków", "amount": None},
    {"id": 4, "city": "Gdańsk", "amount": 150},
]


def test_sort_multi_key():
    out = run_one("transform.sort", {"keys": [{"column": "amount", "descending": True}, {"column": "id"}]}, {"in": ROWS})
    assert [r["id"] for r in out["out"]] == [2, 4, 1, 3]


def test_distinct_subset_keep_last():
    out = run_one("transform.distinct", {"columns": ["city"], "keep": "last"}, {"in": ROWS})
    assert [r["id"] for r in out["out"]] == [2, 3, 4]


def test_split_sends_nulls_to_rest():
    out = run_one("transform.split", {"condition": "amount >= 100"}, {"in": ROWS})
    assert [r["id"] for r in out["match"]] == [2, 4]
    assert [r["id"] for r in out["rest"]] == [1, 3]


def test_lookup_match_and_no_match():
    ref = [{"name": "Kraków", "region": "małopolskie", "x": 1}, {"name": "Kraków", "region": "DUP", "x": 2},
           {"name": "Warszawa", "region": "mazowieckie", "x": 3}]
    out = run_one("transform.lookup", {"keys": ["city"], "ref_keys": ["name"], "columns": ["region"]}, {"in": ROWS, "ref": ref})
    assert [(r["id"], r["region"]) for r in out["match"]] == [(1, "małopolskie"), (2, "mazowieckie"), (3, "małopolskie")]
    assert "x" not in out["match"][0]
    assert [r["id"] for r in out["no_match"]] == [4]


def test_union_optional_inputs_and_missing_columns():
    out = run_one("transform.union", {"source_column": "src"}, {"in1": [{"a": 1}], "in2": [{"a": 2, "b": "x"}], "in3": [{"b": "y"}]})
    assert out["out"] == [
        {"a": 1, "b": None, "src": "in1"},
        {"a": 2, "b": "x", "src": "in2"},
        {"a": None, "b": "y", "src": "in3"},
    ]
    # in1 i in2 są wymagane
    flow = Flow.model_validate({"id": "u", "nodes": [{"id": "s", "type": "source.inline", "config": {"rows": [{"a": 1}]}},
                                                      {"id": "t", "type": "transform.union", "config": {}}],
                                "edges": [{"from": "s.out", "to": "t.in1"}]})
    msgs = [str(p) for p in validate(flow)]
    assert any("'in2'" in m for m in msgs) and not any("'in3'" in m for m in msgs)


def test_cast_decimal_comma_dates_and_lenient():
    rows = [{"p": "1 234,50", "d": "08.12.2026", "n": "12"}, {"p": "abc", "d": "zła", "n": "x"}]
    cfg = {"columns": [
        {"column": "p", "to": "liczba dziesiętna", "decimal_comma": True},
        {"column": "d", "to": "data", "format": "%d.%m.%Y"},
        {"column": "n", "to": "liczba całkowita"},
    ]}
    out = run_one("transform.cast", cfg, {"in": rows})["out"]
    assert out[0]["p"] == 1234.5 and str(out[0]["d"]) == "2026-12-08" and out[0]["n"] == 12
    assert out[1] == {"p": None, "d": None, "n": None}


def test_cast_strict_fails():
    flow = Flow.model_validate({"id": "c", "nodes": [
        {"id": "s", "type": "source.inline", "config": {"rows": [{"n": "x"}]}},
        {"id": "t", "type": "transform.cast", "config": {"strict": True, "columns": [{"column": "n", "to": "liczba całkowita"}]}},
    ], "edges": [{"from": "s.out", "to": "t.in"}]})
    res = run(flow)
    assert not res.ok and res.stats("t").status == "failed"
