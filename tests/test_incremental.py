"""Ładowanie cykliczne: zapamiętane zmienne, funkcje dat, ponawianie, brak danych, log przebiegu."""

import json
from datetime import date, timedelta

import httpx
import sqlalchemy as sa

from etl_studio import engine, expr
from etl_studio.components.sources import RestSource
from etl_studio.control import Task, TaskConfig
from etl_studio.jobs import JobStore, Runner, utcnow
from etl_studio.model import Flow
from etl_studio.registry import register

ATTEMPTS = {"n": 0}


@register
class FlakyTask(Task):
    """Krok testowy: nie udaje się przez pierwsze ``fail_times`` prób."""

    type = "task.test_flaky"
    title = "Test: niestabilny"

    class Config(TaskConfig):
        fail_times: int = 0

    def run(self, ctx):
        ATTEMPTS["n"] += 1
        if ATTEMPTS["n"] <= self.config.fail_times:
            raise ConnectionError(f"chwilowy błąd {ATTEMPTS['n']}")
        return f"udało się za {ATTEMPTS['n']}. razem"


def control(nodes, edges=(), **kw):
    return Flow.model_validate({"id": "inc", "kind": "control", "nodes": nodes, "edges": list(edges), **kw})


def test_date_functions():
    v = {"ostatnia": "2026-12-02", "brak": None}
    assert expr.evaluate("add_days(ostatnia, 1)", v) == "2026-12-03"
    assert expr.evaluate("days_between(ostatnia, '2026-12-09')", v) == 7
    assert expr.evaluate("today()", v) == date.today().isoformat()
    assert expr.evaluate("coalesce(brak, '2026-01-01')", v) == "2026-01-01"
    assert expr.evaluate("min(today(), add_days(ostatnia, 92))", v) == min(date.today().isoformat(), "2027-03-04")


def test_remembered_variable(tmp_path):
    jobs = JobStore(f"sqlite:///{tmp_path / 'etl.db'}")
    flow = control(
        [
            {"id": "licz", "type": "task.set_variable",
             "config": {"name": "licznik", "expression": "licznik + 1", "remember": True}},
            {"id": "psuj", "type": "task.run_flow", "config": {"flow": "brak"}},
        ],
        [{"from": "licz.ok", "to": "psuj.in", "condition": "licznik >= 3"}],
        parameters={"licznik": 0},
    )
    assert engine.run(flow, state=jobs, flows_dir=tmp_path).variables["licznik"] == 1
    assert engine.run(flow, state=jobs, flows_dir=tmp_path).variables["licznik"] == 2
    assert jobs.get_state("inc") == {"licznik": 2}
    res = engine.run(flow, state=jobs, flows_dir=tmp_path)  # 3. przebieg: krok „psuj” się nie udaje
    assert not res.ok and res.variables["licznik"] == 3
    assert jobs.get_state("inc") == {"licznik": 2}  # nieudany przebieg nie przesuwa stanu
    assert jobs.list_state("inc")[0]["name"] == "licznik"
    assert jobs.delete_state("inc", "licznik") == 1 and jobs.get_state("inc") == {}


def test_retry(tmp_path):
    ATTEMPTS["n"] = 0
    ok = control([{"id": "t", "type": "task.test_flaky", "config": {"fail_times": 2, "retries": 2, "retry_delay_s": 0}}])
    res = engine.run(ok)
    assert res.ok and res.stats("t").message == "udało się za 3. razem"
    ATTEMPTS["n"] = 0
    bad = control([{"id": "t", "type": "task.test_flaky", "config": {"fail_times": 5, "retries": 1, "retry_delay_s": 0}}])
    res = engine.run(bad)
    assert not res.ok and ATTEMPTS["n"] == 2 and "chwilowy błąd 2" in res.stats("t").error


def test_404_means_no_data(tmp_path, monkeypatch):
    monkeypatch.setattr(RestSource, "client_factory", staticmethod(
        lambda timeout: httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(404, text="Brak danych")))))
    flow = Flow.model_validate({
        "id": "api",
        "nodes": [
            {"id": "api", "type": "source.rest", "config": {"url": "https://x/y", "empty_on_404": True}},
            {"id": "rozwin", "type": "transform.explode", "config": {"column": "rates"}},
            {"id": "kol", "type": "transform.select", "config": {"columns": ["code", "mid"]}},
            {"id": "out", "type": "target.csv", "config": {"path": str(tmp_path / "o.csv")}},
        ],
        "edges": [{"from": "api.out", "to": "rozwin.in"}, {"from": "rozwin.out", "to": "kol.in"},
                  {"from": "kol.out", "to": "out.in"}],
    })
    res = engine.run(flow)
    assert res.ok and res.rows_written == 0
    assert res.stats("rozwin").message == "brak danych" and res.stats("out").status == "ok"
    flow.nodes[0].config["empty_on_404"] = False
    assert not engine.run(flow).ok


def test_run_log_and_cleanup(tmp_path):
    (tmp_path / "f.json").write_text(json.dumps({
        "id": "f", "kind": "control",
        "nodes": [{"id": "x", "type": "task.set_variable", "config": {"name": "a", "expression": "add_days('2026-01-31', 1)"}}],
    }), encoding="utf-8")
    jobs = JobStore(f"sqlite:///{tmp_path / 'etl.db'}")
    runner = Runner(jobs, tmp_path, None)
    run_id = jobs.enqueue("f")
    runner.run_once()
    run = jobs.get_run(run_id)
    assert run["status"] == "ok" and "✓ x: a = '2026-02-01'" in run["log"] and "Koniec przebiegu" in run["log"]
    listed = jobs.list_runs("f")[0]
    assert listed["has_log"] and "log" not in listed
    assert jobs.cleanup(30) == 0
    assert jobs.cleanup(30, now=utcnow() + timedelta(days=31)) == 1 and jobs.get_run(run_id) is None


def test_migration_adds_log_column(tmp_path):
    url = f"sqlite:///{tmp_path / 'old.db'}"
    eng = sa.create_engine(url)
    with eng.begin() as c:
        c.exec_driver_sql("CREATE TABLE runs (id INTEGER PRIMARY KEY, flow_id VARCHAR(64) NOT NULL, trigger VARCHAR(16) "
                          "NOT NULL, status VARCHAR(16) NOT NULL, created_at DATETIME NOT NULL, started_at DATETIME, "
                          "finished_at DATETIME, error TEXT, nodes TEXT)")
    eng.dispose()
    jobs = JobStore(url)
    run_id = jobs.enqueue("x")
    jobs.finish(run_id, True, [], None, "linia logu")
    assert jobs.get_run(run_id)["log"] == "linia logu"


def test_state_api(tmp_path):
    from fastapi.testclient import TestClient

    from etl_studio.server import create_app

    client = TestClient(create_app(flows_dir=tmp_path, static_dir=tmp_path / "none", background=False))
    flow = {"id": "s", "kind": "control", "nodes": [
        {"id": "z", "type": "task.set_variable", "config": {"name": "w", "expression": "'2026-12-09'", "remember": True}}]}
    assert client.post("/api/run", json=flow).json()["ok"]
    assert client.get("/api/flows/s/state").json()[0]["value"] == "2026-12-09"
    assert client.delete("/api/flows/s/state/w").json() == {"deleted": 1}
    assert client.get("/api/flows/s/state").json() == []
