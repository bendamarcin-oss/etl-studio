import pytest
from fastapi.testclient import TestClient

from etl_studio.server import create_app

FLOW = {
    "id": "demo",
    "name": "Demo",
    "nodes": [
        {"id": "src", "type": "source.inline", "config": {"rows": [{"a": 1}, {"a": 2}, {"a": 3}]}, "position": {"x": 0, "y": 0}},
        {"id": "flt", "type": "transform.filter", "config": {"condition": "a >= 2"}, "position": {"x": 200, "y": 0}},
    ],
    "edges": [{"from": "src.out", "to": "flt.in"}],
}


@pytest.fixture
def client(tmp_path):
    return TestClient(create_app(flows_dir=tmp_path, static_dir=tmp_path / "none"))


def test_components_have_schemas(client):
    comps = {c["type"]: c for c in client.get("/api/components").json()}
    assert comps["transform.join"]["inputs"] == ["left", "right"]
    assert "condition" in comps["transform.filter"]["configSchema"]["properties"]


def test_save_load_list(client):
    assert client.put("/api/flows/demo", json=FLOW).status_code == 200
    assert client.get("/api/flows").json() == [{"id": "demo", "name": "Demo"}]
    loaded = client.get("/api/flows/demo").json()
    assert loaded["edges"] == [{"from": "src.out", "to": "flt.in"}]
    assert loaded["nodes"][1]["position"] == {"x": 200, "y": 0}


def test_bad_ids(client):
    assert client.put("/api/flows/other", json=FLOW).status_code == 400
    assert client.get("/api/flows/..%2Fetc").status_code in (400, 404)
    assert client.get("/api/flows/missing").status_code == 404


def test_validate_and_run_with_preview(client):
    assert client.post("/api/validate", json=FLOW).json() == {"problems": []}
    res = client.post("/api/run", json=FLOW).json()
    assert res["ok"]
    flt = next(n for n in res["nodes"] if n["node"] == "flt")
    assert flt["rows_out"] == {"out": 2}
    assert res["previews"]["flt.out"]["rows"] == [{"a": 2}, {"a": 3}]
    assert res["previews"]["flt.out"]["columns"] == [{"name": "a", "type": "Int64"}]


def test_run_invalid_returns_problems(client):
    bad = {**FLOW, "edges": []}
    res = client.post("/api/run", json=bad).json()
    assert not res["ok"]
    assert any("Niepodłączone" in p["message"] for p in res["problems"])
