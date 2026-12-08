import json
import time
from datetime import datetime

import pytest
from fastapi.testclient import TestClient

from etl_studio.jobs import JobStore, Runner, next_fire
from etl_studio.server import create_app

FLOW = {
    "id": "demo",
    "nodes": [
        {"id": "src", "type": "source.inline", "config": {"rows": [{"a": 1}, {"a": 2}]}},
        {"id": "flt", "type": "transform.filter", "config": {"condition": "a > 1"}},
    ],
    "edges": [{"from": "src.out", "to": "flt.in"}],
}


@pytest.fixture
def jobs(tmp_path):
    return JobStore(f"sqlite:///{tmp_path / 'etl.db'}")


def test_next_fire_respects_timezone():
    # 6:00 w Warszawie zimą = 5:00 UTC, latem = 4:00 UTC
    assert next_fire("0 6 * * *", "Europe/Warsaw", datetime(2026, 12, 8, 10, 0)) == datetime(2026, 12, 9, 5, 0)
    assert next_fire("0 6 * * *", "Europe/Warsaw", datetime(2026, 7, 1, 10, 0)) == datetime(2026, 7, 2, 4, 0)


def test_queue_claim_finish(jobs):
    a, b = jobs.enqueue("x"), jobs.enqueue("y", "schedule")
    first = jobs.claim_next()
    assert first["id"] == a and first["status"] == "running"
    assert jobs.claim_next()["id"] == b
    assert jobs.claim_next() is None
    jobs.finish(a, True, [{"node": "n", "rows_out": {"out": 3}}])
    run = jobs.get_run(a)
    assert run["status"] == "ok" and run["nodes"][0]["rows_out"] == {"out": 3}
    assert run["created_at"].endswith("Z")
    assert jobs.recover() == 1  # b było „running”
    assert jobs.get_run(b)["status"] == "failed"
    assert [r["id"] for r in jobs.list_runs()] == [b, a]
    assert [r["id"] for r in jobs.list_runs("x")] == [a]


def test_schedule_enqueues_once_per_due_time(jobs):
    with pytest.raises(ValueError):
        jobs.put_schedule("demo", "nie cron")
    with pytest.raises(ValueError):
        jobs.put_schedule("demo", "0 6 * * *", "Mars/Olympus")
    s = jobs.put_schedule("demo", "*/5 * * * *")
    assert s["enabled"] and s["next_run_at"]
    due_time = datetime.fromisoformat(s["next_run_at"].rstrip("Z"))
    assert jobs.enqueue_due(due_time.replace(minute=due_time.minute) ) != []
    assert jobs.enqueue_due(due_time) == []  # termin przesunięty, drugi raz nic
    s2 = jobs.get_schedule("demo")
    assert datetime.fromisoformat(s2["next_run_at"].rstrip("Z")) > due_time
    jobs.put_schedule("demo", "*/5 * * * *", enabled=False)
    assert jobs.get_schedule("demo")["next_run_at"] is None
    assert jobs.enqueue_due(datetime(2100, 1, 1)) == []
    assert jobs.delete_schedule("demo") is True


def test_runner_records_success_and_failures(tmp_path, jobs, store):
    (tmp_path / "demo.json").write_text(json.dumps(FLOW))
    bad = {**FLOW, "id": "bad", "nodes": [FLOW["nodes"][0], {"id": "flt", "type": "transform.filter", "config": {"condition": "zz = 1"}}]}
    (tmp_path / "bad.json").write_text(json.dumps(bad))
    runner = Runner(jobs, tmp_path, store)
    ok, fail, missing = jobs.enqueue("demo"), jobs.enqueue("bad"), jobs.enqueue("nope")
    assert [runner.run_once() for _ in range(3)] == [ok, fail, missing]
    assert runner.run_once() is None
    r_ok, r_fail, r_missing = jobs.get_run(ok), jobs.get_run(fail), jobs.get_run(missing)
    assert r_ok["status"] == "ok"
    assert next(n for n in r_ok["nodes"] if n["node"] == "flt")["rows_out"] == {"out": 1}
    assert r_fail["status"] == "failed" and r_fail["error"].startswith("[flt]")
    assert r_missing["status"] == "failed" and "nope" in r_missing["error"]


def test_api_runs_and_schedule(tmp_path):
    client = TestClient(create_app(tmp_path, tmp_path / "none", background=False))
    assert client.post("/api/flows/demo/runs").status_code == 404
    client.put("/api/flows/demo", json=FLOW)
    run = client.post("/api/flows/demo/runs").json()
    assert run["status"] == "queued"
    client.app.state.runner.run_once()
    assert client.get(f"/api/runs/{run['id']}").json()["status"] == "ok"
    assert len(client.get("/api/runs", params={"flow_id": "demo"}).json()) == 1
    assert client.put("/api/flows/demo/schedule", json={"cron": "xx"}).status_code == 400
    s = client.put("/api/flows/demo/schedule", json={"cron": "0 6 * * 1-5"}).json()
    assert s["timezone"] == "Europe/Warsaw"
    assert client.get("/api/schedules").json()[0]["flow_id"] == "demo"
    assert client.delete("/api/flows/demo/schedule").json() == {"ok": True}
    assert client.get("/api/flows/demo/schedule").json() is None


def test_background_worker_executes_queued_run(tmp_path):
    app = create_app(tmp_path, tmp_path / "none", background=True)
    app.state.runner.poll_s = 0.1
    with TestClient(app) as client:
        client.put("/api/flows/demo", json=FLOW)
        run_id = client.post("/api/flows/demo/runs").json()["id"]
        for _ in range(100):
            status = client.get(f"/api/runs/{run_id}").json()["status"]
            if status in ("ok", "failed"):
                break
            time.sleep(0.05)
    assert status == "ok"


def test_job_store_on_postgres(postgres):
    url = f"postgresql+psycopg://{postgres['username']}@{postgres['host']}:{postgres['port']}/{postgres['database']}"
    pg = JobStore(url)
    run_id = pg.enqueue("demo")
    assert pg.claim_next()["id"] == run_id
    pg.finish(run_id, False, error="x")
    assert pg.get_run(run_id)["status"] == "failed"
    pg.put_schedule("demo", "0 6 * * *")
    assert pg.get_schedule("demo")["cron"] == "0 6 * * *"
