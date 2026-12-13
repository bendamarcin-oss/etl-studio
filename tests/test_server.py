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
    return TestClient(create_app(flows_dir=tmp_path, static_dir=tmp_path / "none", background=False))


def test_components_have_schemas(client):
    comps = {c["type"]: c for c in client.get("/api/components").json()}
    assert comps["transform.join"]["inputs"] == ["left", "right"]
    assert "condition" in comps["transform.filter"]["configSchema"]["properties"]


def test_save_load_list(client):
    assert client.put("/api/flows/demo", json=FLOW).status_code == 200
    assert client.get("/api/flows").json() == [{"id": "demo", "name": "Demo", "kind": "data"}]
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


def test_connections_api(client):
    assert set(client.get("/api/connection-types").json()) == {"sql", "http", "smtp"}
    r = client.put("/api/connections/db", json={"kind": "sql", "dialect": "sqlite", "database": ":memory:", "password": "x"})
    assert r.status_code == 200 and r.json()["password"] == "********"
    assert client.post("/api/connections/db/test").json()["ok"] is True
    assert client.put("/api/connections/bad name", json={"kind": "sql", "dialect": "sqlite", "database": "x"}).status_code == 400
    assert client.delete("/api/connections/db").json() == {"ok": True}
    assert client.get("/api/connections").json() == {}
    assert client.get("/api/flows").json() == []  # plik połączeń nie jest przepływem


def test_overview(client):
    from etl_studio.cronfmt import describe

    assert describe("0 7 * * *") == "codziennie o 7:00"
    assert describe("30 7 * * 1-5") == "w dni robocze o 7:30"
    assert describe("*/15 * * * *") == "co 15 minut"
    assert describe("0 8 * * 1") == "w poniedziałki o 8:00"
    assert describe("0 6,18 * * *") == "codziennie o 6:00 i 18:00"
    assert describe("5 4 1 2 *") == "5 4 1 2 *"

    flow = {"id": "a", "name": "A", "nodes": [{"id": "x", "type": "source.inline", "config": {"rows": [{"n": 1}]}}]}
    client.put("/api/flows/a", json=flow)
    client.put("/api/flows/b", json={"id": "b", "kind": "control", "nodes": []})
    client.put("/api/flows/a/schedule", json={"cron": "0 7 * * *", "timezone": "Europe/Warsaw", "enabled": True})
    client.post("/api/flows/a/runs")
    ov = {f["id"]: f for f in client.get("/api/overview").json()}
    assert ov["a"]["schedule"]["description"] == "codziennie o 7:00" and ov["a"]["schedule"]["enabled"]
    assert ov["a"]["last_run"]["status"] in ("queued", "running", "ok") and ov["a"]["nodes"] == 1
    assert ov["b"]["kind"] == "control" and ov["b"]["schedule"] is None and ov["b"]["last_run"] is None


def test_dry_run_skips_targets_and_profiles_columns(client, tmp_path):
    out = tmp_path / "wynik.csv"
    flow = {
        **FLOW,
        "nodes": [
            {"id": "src", "type": "source.inline",
             "config": {"rows": [{"a": 1, "b": "x"}, {"a": 2, "b": None}, {"a": 3, "b": "x"}]},
             "position": {"x": 0, "y": 0}},
            {"id": "csv", "type": "target.csv", "config": {"path": str(out)}, "position": {"x": 200, "y": 0}},
        ],
        "edges": [{"from": "src.out", "to": "csv.in"}],
    }
    res = client.post("/api/run", params={"dry_run": True}, json=flow).json()
    assert res["ok"]
    assert not out.exists()
    csv = next(n for n in res["nodes"] if n["node"] == "csv")
    assert csv["message"] == "podgląd: bez zapisu"
    prof = {p["name"]: p for p in res["previews"]["src.out"]["profile"]}
    assert prof["a"] == {"name": "a", "nulls": 0, "distinct": 3, "min": "1", "max": "3"}
    assert prof["b"]["nulls"] == 1 and prof["b"]["distinct"] == 1 and prof["b"]["max"] == "x"
    # Zwykły przebieg zapisuje.
    assert client.post("/api/run", json=flow).json()["ok"]
    assert out.exists()
