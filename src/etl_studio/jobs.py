"""Przebiegi w tle: kolejka zadań, worker i harmonogram (cron).

Metadane (historia przebiegów, harmonogramy) trzymane są w bazie SQL:
domyślnie SQLite w ``<katalog przepływów>/.etl/etl.db``, opcjonalnie PostgreSQL
przez ``ETL_DATABASE_URL``. Kolejka to tabela ``runs``; worker pobiera zadania
atomowym UPDATE, więc kilku workerów może pracować na jednej bazie.
"""

from __future__ import annotations

import json
import logging
import threading
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from collections.abc import Callable
from typing import Any
from zoneinfo import ZoneInfo

import sqlalchemy as sa
from croniter import croniter

from . import engine
from .connections import ConnectionStore
from .model import Flow

log = logging.getLogger("etl_studio.jobs")

DEFAULT_TZ = "Europe/Warsaw"

metadata = sa.MetaData()
runs = sa.Table(
    "runs",
    metadata,
    sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
    sa.Column("flow_id", sa.String(64), nullable=False, index=True),
    sa.Column("trigger", sa.String(16), nullable=False),  # manual | schedule
    sa.Column("status", sa.String(16), nullable=False, index=True),  # queued | running | ok | failed
    sa.Column("created_at", sa.DateTime, nullable=False),
    sa.Column("started_at", sa.DateTime),
    sa.Column("finished_at", sa.DateTime),
    sa.Column("error", sa.Text),
    sa.Column("nodes", sa.Text),  # JSON: statystyki węzłów
)
schedules = sa.Table(
    "schedules",
    metadata,
    sa.Column("flow_id", sa.String(64), primary_key=True),
    sa.Column("cron", sa.String(100), nullable=False),
    sa.Column("timezone", sa.String(64), nullable=False, default=DEFAULT_TZ),
    sa.Column("enabled", sa.Boolean, nullable=False, default=True),
    sa.Column("next_run_at", sa.DateTime),
    sa.Column("last_run_at", sa.DateTime),
)


def utcnow() -> datetime:
    """Czas UTC bez strefy (tak zapisujemy w bazie)."""
    return datetime.now(UTC).replace(tzinfo=None, microsecond=0)


def iso(dt: datetime | None) -> str | None:
    return dt.replace(tzinfo=UTC).isoformat().replace("+00:00", "Z") if dt else None


def next_fire(cron: str, tz: str, after_utc: datetime) -> datetime:
    """Najbliższy termin z wyrażenia cron liczonego w strefie ``tz``, zwracany jako UTC bez strefy."""
    zone = ZoneInfo(tz)
    local = after_utc.replace(tzinfo=UTC).astimezone(zone)
    nxt = croniter(cron, local).get_next(datetime)
    return nxt.astimezone(UTC).replace(tzinfo=None)


def validate_cron(cron: str, tz: str) -> None:
    if not croniter.is_valid(cron):
        raise ValueError(f"Niepoprawne wyrażenie cron: {cron!r}")
    try:
        ZoneInfo(tz)
    except Exception:  # noqa: BLE001
        raise ValueError(f"Nieznana strefa czasowa: {tz!r}") from None


class JobStore:
    def __init__(self, url: str):
        kwargs: dict[str, Any] = {}
        if url.startswith("sqlite"):
            kwargs["connect_args"] = {"check_same_thread": False, "timeout": 30}
        self.engine = sa.create_engine(url, **kwargs)
        if url.startswith("sqlite"):

            @sa.event.listens_for(self.engine, "connect")
            def _wal(dbapi_conn, _):  # pragma: no cover - konfiguracja
                dbapi_conn.execute("PRAGMA journal_mode=WAL")

        metadata.create_all(self.engine)

    # --- przebiegi -------------------------------------------------------
    def enqueue(self, flow_id: str, trigger: str = "manual") -> int:
        with self.engine.begin() as c:
            res = c.execute(runs.insert().values(flow_id=flow_id, trigger=trigger, status="queued", created_at=utcnow()))
            return int(res.inserted_primary_key[0])

    def claim_next(self) -> dict[str, Any] | None:
        with self.engine.begin() as c:
            row = c.execute(
                sa.select(runs.c.id).where(runs.c.status == "queued").order_by(runs.c.id).limit(1)
            ).first()
            if row is None:
                return None
            res = c.execute(
                runs.update()
                .where(runs.c.id == row.id, runs.c.status == "queued")
                .values(status="running", started_at=utcnow())
            )
            if res.rowcount != 1:  # ktoś inny był szybszy
                return None
        return self.get_run(row.id)

    def finish(self, run_id: int, ok: bool, nodes: list[dict[str, Any]] | None = None, error: str | None = None) -> None:
        with self.engine.begin() as c:
            c.execute(
                runs.update()
                .where(runs.c.id == run_id)
                .values(
                    status="ok" if ok else "failed",
                    finished_at=utcnow(),
                    error=error,
                    nodes=json.dumps(nodes or [], ensure_ascii=False),
                )
            )

    def recover(self) -> int:
        """Po restarcie: przebiegi oznaczone jako „running” nie mają już wykonawcy."""
        with self.engine.begin() as c:
            res = c.execute(
                runs.update()
                .where(runs.c.status == "running")
                .values(status="failed", finished_at=utcnow(), error="Przerwany: restart serwera")
            )
            return res.rowcount

    @staticmethod
    def _run_dict(row) -> dict[str, Any]:
        d = dict(row._mapping)
        for k in ("created_at", "started_at", "finished_at"):
            d[k] = iso(d[k])
        d["nodes"] = json.loads(d["nodes"]) if d["nodes"] else []
        return d

    def get_run(self, run_id: int) -> dict[str, Any] | None:
        with self.engine.connect() as c:
            row = c.execute(sa.select(runs).where(runs.c.id == run_id)).first()
        return self._run_dict(row) if row else None

    def list_runs(self, flow_id: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
        q = sa.select(runs).order_by(runs.c.id.desc()).limit(limit)
        if flow_id:
            q = q.where(runs.c.flow_id == flow_id)
        with self.engine.connect() as c:
            return [self._run_dict(r) for r in c.execute(q)]

    # --- harmonogramy ----------------------------------------------------
    @staticmethod
    def _sched_dict(row) -> dict[str, Any]:
        d = dict(row._mapping)
        d["next_run_at"] = iso(d["next_run_at"])
        d["last_run_at"] = iso(d["last_run_at"])
        return d

    def get_schedule(self, flow_id: str) -> dict[str, Any] | None:
        with self.engine.connect() as c:
            row = c.execute(sa.select(schedules).where(schedules.c.flow_id == flow_id)).first()
        return self._sched_dict(row) if row else None

    def list_schedules(self) -> list[dict[str, Any]]:
        with self.engine.connect() as c:
            return [self._sched_dict(r) for r in c.execute(sa.select(schedules).order_by(schedules.c.flow_id))]

    def put_schedule(self, flow_id: str, cron: str, tz: str = DEFAULT_TZ, enabled: bool = True) -> dict[str, Any]:
        validate_cron(cron, tz)
        values = {
            "cron": cron,
            "timezone": tz,
            "enabled": enabled,
            "next_run_at": next_fire(cron, tz, utcnow()) if enabled else None,
        }
        with self.engine.begin() as c:
            res = c.execute(schedules.update().where(schedules.c.flow_id == flow_id).values(**values))
            if res.rowcount == 0:
                c.execute(schedules.insert().values(flow_id=flow_id, **values))
        return self.get_schedule(flow_id)  # type: ignore[return-value]

    def delete_schedule(self, flow_id: str) -> bool:
        with self.engine.begin() as c:
            return c.execute(schedules.delete().where(schedules.c.flow_id == flow_id)).rowcount > 0

    def enqueue_due(self, now: datetime | None = None) -> list[int]:
        """Dodaje do kolejki przebiegi z harmonogramów, których termin minął."""
        now = now or utcnow()
        created: list[int] = []
        with self.engine.connect() as c:
            due = c.execute(
                sa.select(schedules).where(schedules.c.enabled.is_(True), schedules.c.next_run_at <= now)
            ).all()
        for s in due:
            nxt = next_fire(s.cron, s.timezone, now)
            with self.engine.begin() as c:
                # warunek na stary termin chroni przed podwójnym uruchomieniem przez dwa schedulery
                res = c.execute(
                    schedules.update()
                    .where(schedules.c.flow_id == s.flow_id, schedules.c.next_run_at == s.next_run_at)
                    .values(next_run_at=nxt, last_run_at=now)
                )
            if res.rowcount == 1:
                created.append(self.enqueue(s.flow_id, "schedule"))
                log.info("Harmonogram: przepływ %s dodany do kolejki, następny termin %s UTC", s.flow_id, nxt)
        return created


class Runner:
    """Wykonuje zadania z kolejki (worker) i pilnuje harmonogramów (scheduler)."""

    def __init__(
        self,
        jobs: JobStore,
        flows_dir: Path,
        connections: ConnectionStore,
        poll_s: float = 2.0,
        on_finished: Callable[[dict[str, Any]], Any] | None = None,
    ):
        self.jobs, self.flows_dir, self.connections, self.poll_s = jobs, Path(flows_dir), connections, poll_s
        self.on_finished = on_finished
        self._stop = threading.Event()
        self._threads: list[threading.Thread] = []

    def run_once(self) -> int | None:
        """Pobiera jedno zadanie i je wykonuje. Zwraca id przebiegu albo None, gdy kolejka jest pusta."""
        job = self.jobs.claim_next()
        if job is None:
            return None
        run_id = job["id"]
        try:
            flow = Flow.load(self.flows_dir / f"{job['flow_id']}.json")
            result = engine.run(flow, connections=self.connections, flows_dir=self.flows_dir)
            failed = next((n for n in result.nodes if n.status == "failed"), None)
            self.jobs.finish(
                run_id,
                result.ok,
                [asdict(n) for n in result.nodes],
                f"[{failed.node}] {failed.error}" if failed else None,
            )
        except engine.FlowInvalid as e:
            self.jobs.finish(run_id, False, error="Przepływ niepoprawny:\n" + "\n".join(str(p) for p in e.problems))
        except FileNotFoundError:
            self.jobs.finish(run_id, False, error=f"Nie ma zapisanego przepływu {job['flow_id']!r}")
        except Exception as e:  # noqa: BLE001
            log.exception("Przebieg %s zakończony wyjątkiem", run_id)
            self.jobs.finish(run_id, False, error=f"{type(e).__name__}: {e}")
        if self.on_finished is not None:
            finished = self.jobs.get_run(run_id)
            if finished is not None:
                self.on_finished(finished)
        return run_id

    def _worker_loop(self) -> None:
        while not self._stop.is_set():
            try:
                if self.run_once() is None:
                    self._stop.wait(self.poll_s)
            except Exception:  # noqa: BLE001
                log.exception("Błąd workera")
                self._stop.wait(self.poll_s)

    def _scheduler_loop(self) -> None:
        while not self._stop.is_set():
            try:
                self.jobs.enqueue_due()
            except Exception:  # noqa: BLE001
                log.exception("Błąd harmonogramu")
            self._stop.wait(15)

    def start(self, workers: int = 1, scheduler: bool = True) -> None:
        recovered = self.jobs.recover()
        if recovered:
            log.warning("Oznaczono %d przerwanych przebiegów jako nieudane", recovered)
        targets = [self._worker_loop] * workers + ([self._scheduler_loop] if scheduler else [])
        for i, target in enumerate(targets):
            t = threading.Thread(target=target, name=f"etl-{i}", daemon=True)
            t.start()
            self._threads.append(t)

    def stop(self) -> None:
        self._stop.set()
        for t in self._threads:
            t.join(timeout=10)
