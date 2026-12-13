"""API dla edytora wizualnego (FastAPI).

Przepływy trzymane są jako pliki JSON w katalogu ``ETL_FLOWS_DIR`` (domyślnie ``./flows``).
``/api/run`` uruchamia przepływ od razu (do testów w edytorze, z podglądem danych);
``/api/flows/{id}/runs`` dodaje przebieg do kolejki, który wykona worker w tle.
"""

from __future__ import annotations

import json
import logging
import os
import re

import polars as pl
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from contextlib import asynccontextmanager

from . import engine, registry
from .jobs import DEFAULT_TZ, JobStore, Runner
from .notify import NotificationSettings, Notifier
from .connections import ConnectionStore, connection_schemas
from .model import Flow

log = logging.getLogger("etl_studio.server")

PREVIEW_ROWS = 1000
_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")


class ScheduleIn(BaseModel):
    cron: str
    timezone: str = DEFAULT_TZ
    enabled: bool = True


class FlowSummary(BaseModel):
    id: str
    name: str | None = None
    kind: str = "data"



def _short(v: Any, limit: int = 60) -> str | None:
    if v is None:
        return None
    text = str(v)
    return text if len(text) <= limit else text[: limit - 1] + "…"


def profile(df: Any) -> list[dict[str, Any]]:
    """Profil kolumn na całych danych (nie tylko na podglądzie): braki, różne wartości, min, max."""
    out = []
    for name in df.columns:
        col = df.get_column(name)
        item: dict[str, Any] = {"name": name, "nulls": col.null_count(), "distinct": None, "min": None, "max": None}
        try:
            item["distinct"] = col.drop_nulls().n_unique()
        except Exception:  # noqa: BLE001 - typy zagnieżdżone
            pass
        if col.dtype.is_numeric() or col.dtype.is_temporal() or col.dtype == pl.String or col.dtype == pl.Boolean:
            try:
                item["min"], item["max"] = _short(col.min()), _short(col.max())
            except Exception:  # noqa: BLE001
                pass
        out.append(item)
    return out

def create_app(
    flows_dir: str | Path | None = None,
    static_dir: str | Path | None = None,
    *,
    background: bool = True,
    workers: int = 1,
    database_url: str | None = None,
) -> FastAPI:
    flows = Path(flows_dir or os.environ.get("ETL_FLOWS_DIR", "flows"))
    (flows / ".etl").mkdir(parents=True, exist_ok=True)
    store = ConnectionStore(flows / ".etl" / "connections.json")
    try:
        store.migrate_secrets()
    except Exception as e:  # noqa: BLE001 - sekrety zostają w pliku, połączenia dalej działają
        log.warning("Nie udało się przenieść sekretów do Menedżera poświadczeń: %s", e)
    db_url = database_url or os.environ.get("ETL_DATABASE_URL") or f"sqlite:///{(flows / '.etl' / 'etl.db').resolve()}"
    jobs = JobStore(db_url)
    notifier = Notifier(flows / ".etl" / "notifications.json", store)
    keep_days = int(os.environ.get("ETL_RUNS_KEEP_DAYS", "90") or 0) or None
    runner = Runner(jobs, flows, store, on_finished=notifier.run_finished, keep_days=keep_days)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        if background:
            runner.start(workers=workers)
        yield
        runner.stop()

    app = FastAPI(title="ETL Studio", lifespan=lifespan)
    app.state.jobs = jobs
    app.state.runner = runner
    app.state.notifier = notifier

    def path_for(flow_id: str) -> Path:
        if not _ID.match(flow_id):
            raise HTTPException(400, "Niepoprawny identyfikator przepływu (litery, cyfry, - i _)")
        return flows / f"{flow_id}.json"

    @app.get("/api/components")
    def components() -> list[dict[str, Any]]:
        return [c.describe() for c in registry.all_components()]

    @app.get("/api/flows")
    def list_flows() -> list[FlowSummary]:
        out = []
        for p in sorted(flows.glob("*.json")):
            try:
                data = json.loads(p.read_text(encoding="utf-8"))
                out.append(FlowSummary(id=p.stem, name=data.get("name"), kind=data.get("kind", "data")))
            except (OSError, ValueError):
                continue
        return out

    @app.get("/api/flows/{flow_id}", response_model_exclude_none=True)
    def get_flow(flow_id: str) -> Flow:
        p = path_for(flow_id)
        if not p.exists():
            raise HTTPException(404, "Nie ma takiego przepływu")
        return Flow.load(p)

    @app.put("/api/flows/{flow_id}", response_model_exclude_none=True)
    def save_flow(flow_id: str, flow: Flow) -> Flow:
        p = path_for(flow_id)
        if flow.id != flow_id:
            raise HTTPException(400, "Identyfikator w treści różni się od adresu")
        p.write_text(flow.model_dump_json(by_alias=True, indent=2, exclude_none=True), encoding="utf-8")
        return flow

    def require_flow(flow_id: str) -> None:
        if not path_for(flow_id).exists():
            raise HTTPException(404, "Nie ma takiego przepływu (zapisz go najpierw)")

    @app.post("/api/flows/{flow_id}/runs")
    def enqueue_run(flow_id: str) -> dict[str, Any]:
        require_flow(flow_id)
        return jobs.get_run(jobs.enqueue(flow_id, "manual"))  # type: ignore[return-value]

    @app.get("/api/runs")
    def list_runs(flow_id: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
        return jobs.list_runs(flow_id, min(max(limit, 1), 500))

    @app.get("/api/flows/{flow_id}/state")
    def get_state(flow_id: str) -> list[dict[str, Any]]:
        return jobs.list_state(flow_id)

    @app.delete("/api/flows/{flow_id}/state/{name}")
    def delete_state(flow_id: str, name: str) -> dict[str, int]:
        return {"deleted": jobs.delete_state(flow_id, name)}

    @app.get("/api/runs/{run_id}")
    def get_run(run_id: int) -> dict[str, Any]:
        run = jobs.get_run(run_id)
        if run is None:
            raise HTTPException(404, "Nie ma takiego przebiegu")
        return run

    @app.get("/api/overview")
    def overview() -> list[dict[str, Any]]:
        """Lista przepływów z harmonogramem i ostatnim przebiegiem (ekran „Przepływy”)."""
        from datetime import datetime, timezone

        from .cronfmt import describe

        scheds = {s["flow_id"]: s for s in jobs.list_schedules()}
        out = []
        for p in sorted(flows.glob("*.json")):
            try:
                data = json.loads(p.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            sched = scheds.get(p.stem)
            last = jobs.list_runs(p.stem, 1)
            out.append({
                "id": p.stem,
                "name": data.get("name"),
                "kind": data.get("kind", "data"),
                "nodes": len(data.get("nodes", [])),
                "modified": datetime.fromtimestamp(p.stat().st_mtime, timezone.utc).isoformat(),
                "schedule": {**sched, "description": describe(sched["cron"])} if sched else None,
                "last_run": last[0] if last else None,
            })
        return out

    @app.get("/api/schedules")
    def list_schedules() -> list[dict[str, Any]]:
        return jobs.list_schedules()

    @app.get("/api/flows/{flow_id}/schedule")
    def get_schedule(flow_id: str) -> dict[str, Any] | None:
        path_for(flow_id)
        return jobs.get_schedule(flow_id)

    @app.put("/api/flows/{flow_id}/schedule")
    def put_schedule(flow_id: str, body: ScheduleIn) -> dict[str, Any]:
        require_flow(flow_id)
        try:
            return jobs.put_schedule(flow_id, body.cron, body.timezone, body.enabled)
        except ValueError as e:
            raise HTTPException(400, str(e)) from None

    @app.delete("/api/flows/{flow_id}/schedule")
    def delete_schedule(flow_id: str) -> dict[str, bool]:
        path_for(flow_id)
        return {"ok": jobs.delete_schedule(flow_id)}

    @app.get("/api/notifications")
    def get_notifications() -> NotificationSettings:
        return notifier.load()

    @app.put("/api/notifications")
    def put_notifications(settings: NotificationSettings) -> NotificationSettings:
        try:
            return notifier.save(settings)
        except ValueError as e:
            raise HTTPException(400, str(e)) from None

    @app.post("/api/notifications/test")
    def test_notifications(settings: NotificationSettings) -> dict[str, Any]:
        try:
            notifier.send_test(settings)
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "message": f"{type(e).__name__}: {e}"}
        return {"ok": True, "message": f"Wysłano do: {', '.join(settings.recipients)}"}

    @app.get("/api/connection-types")
    def connection_types() -> dict[str, Any]:
        return connection_schemas()

    @app.get("/api/secrets")
    def secrets_info() -> dict[str, str]:
        return {"backend": store.secrets, "description": store.describe_secrets()}

    @app.get("/api/connections")
    def list_connections() -> dict[str, dict[str, Any]]:
        return store.list_masked()

    @app.put("/api/connections/{name}")
    def save_connection(name: str, data: dict[str, Any]) -> dict[str, Any]:
        try:
            store.save(name, data)
        except ValueError as e:
            raise HTTPException(400, str(e)) from None
        return store.list_masked()[name]

    @app.delete("/api/connections/{name}")
    def delete_connection(name: str) -> dict[str, bool]:
        try:
            store.delete(name)
        except KeyError:
            raise HTTPException(404, "Nie ma takiego połączenia") from None
        return {"ok": True}

    @app.post("/api/connections/{name}/test")
    def test_connection(name: str) -> dict[str, Any]:
        try:
            conn = store.get(name)
        except KeyError:
            raise HTTPException(404, "Nie ma takiego połączenia") from None
        try:
            if conn.kind == "smtp":
                with conn.open(timeout=15):
                    pass
                return {"ok": True, "message": "Logowanie do serwera SMTP udane"}
            if conn.kind == "sql":
                import sqlalchemy as sa

                eng = conn.engine()
                try:
                    with eng.connect() as c:
                        c.execute(sa.text("SELECT 1"))
                finally:
                    eng.dispose()
            else:
                import httpx

                r = httpx.get(conn.base_url, headers=conn.request_headers(), auth=conn.basic_auth(), timeout=15)
                if r.status_code >= 500:
                    return {"ok": False, "message": f"Serwer odpowiedział {r.status_code}"}
                return {"ok": True, "message": f"Odpowiedź HTTP {r.status_code}"}
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "message": f"{type(e).__name__}: {e}"}
        return {"ok": True, "message": "Połączenie działa"}

    @app.post("/api/validate")
    def validate(flow: Flow) -> dict[str, Any]:
        return {"problems": [{"node": p.node, "message": p.message} for p in engine.validate(flow, store)]}

    @app.post("/api/run")
    def run(flow: Flow, dry_run: bool = False) -> dict[str, Any]:
        """Przebieg w edytorze; ``dry_run`` = podgląd bez zapisu do celów."""
        try:
            result = engine.run(
                flow, keep_outputs=True, connections=store, flows_dir=flows, state=jobs,
                dry_run=dry_run and flow.kind == "data",
            )
        except engine.FlowInvalid as e:
            return {
                "ok": False,
                "problems": [{"node": p.node, "message": p.message} for p in e.problems],
                "nodes": [],
                "previews": {},
            }
        previews = {
            ref: {
                "columns": [{"name": n, "type": str(t)} for n, t in df.schema.items()],
                "rows": json.loads(df.head(PREVIEW_ROWS).write_json()),
                "total": df.height,
                "profile": profile(df),
            }
            for ref, df in result.outputs.items()
        }
        return {
            "ok": result.ok,
            "problems": [],
            "nodes": [n.__dict__ for n in result.nodes],
            "previews": previews,
        }

    # Zbudowany edytor jest w paczce (src/etl_studio/static), więc do uruchomienia nie trzeba Node.js.
    static = Path(static_dir) if static_dir else Path(__file__).resolve().parent / "static"
    if (static / "index.html").is_file():
        app.mount("/assets", StaticFiles(directory=static / "assets"), name="assets")

        @app.get("/{_path:path}", include_in_schema=False)
        def spa(_path: str) -> FileResponse:
            return FileResponse(static / "index.html")

    return app


def serve() -> None:
    import argparse

    import uvicorn

    parser = argparse.ArgumentParser(prog="etl-studio-server")
    parser.add_argument("--host", default=os.environ.get("ETL_HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(os.environ.get("ETL_PORT", "8765")))
    parser.add_argument("--flows", default=None, help="Katalog z przepływami (domyślnie ./flows)")
    parser.add_argument("--workers", type=int, default=1, help="Liczba równoległych przebiegów w tle")
    parser.add_argument("--no-background", action="store_true", help="Bez workera i harmonogramu")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    app = create_app(args.flows, background=not args.no_background, workers=args.workers)
    print(f"ETL Studio: http://{args.host}:{args.port}")
    uvicorn.run(app, host=args.host, port=args.port)
