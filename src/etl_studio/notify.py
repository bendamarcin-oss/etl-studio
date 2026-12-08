"""Powiadomienia e-mail o wynikach przebiegów."""

from __future__ import annotations

import json
import logging
import socket
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from .connections import ConnectionStore

log = logging.getLogger("etl_studio.notify")


class NotificationSettings(BaseModel):
    enabled: bool = Field(False, title="Wysyłaj powiadomienia")
    smtp_connection: str | None = Field(None, title="Połączenie SMTP")
    recipients: list[str] = Field(default_factory=list, title="Odbiorcy")
    on_failure: bool = Field(True, title="Po nieudanym przebiegu")
    on_success: bool = Field(False, title="Po udanym przebiegu")
    only_scheduled: bool = Field(
        False, title="Tylko przebiegi z harmonogramu", description="Bez powiadomień o przebiegach uruchomionych ręcznie"
    )
    app_url: str | None = Field(None, title="Adres aplikacji w treści e-maila", description="np. http://127.0.0.1:8765")


class Notifier:
    def __init__(self, path: Path, connections: ConnectionStore):
        self.path = Path(path)
        self.connections = connections

    def load(self) -> NotificationSettings:
        if not self.path.exists():
            return NotificationSettings()
        return NotificationSettings.model_validate(json.loads(self.path.read_text(encoding="utf-8")))

    def save(self, settings: NotificationSettings) -> NotificationSettings:
        if settings.enabled:
            if not settings.smtp_connection:
                raise ValueError("Wybierz połączenie SMTP")
            if not settings.recipients:
                raise ValueError("Podaj co najmniej jednego odbiorcę")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(settings.model_dump_json(indent=2), encoding="utf-8")
        return settings

    def _smtp(self, settings: NotificationSettings):
        if not settings.smtp_connection:
            raise ValueError("Nie wybrano połączenia SMTP")
        conn = self.connections.get(settings.smtp_connection)
        if conn.kind != "smtp":
            raise ValueError(f"Połączenie {settings.smtp_connection!r} nie jest typu SMTP")
        return conn

    def send_test(self, settings: NotificationSettings | None = None) -> None:
        settings = settings or self.load()
        if not settings.recipients:
            raise ValueError("Podaj co najmniej jednego odbiorcę")
        self._smtp(settings).send(
            settings.recipients,
            "[ETL Studio] Test powiadomień",
            f"To jest testowa wiadomość z ETL Studio na komputerze {socket.gethostname()}.\n"
            "Jeśli ją widzisz, powiadomienia o przebiegach będą docierać.",
        )

    def run_finished(self, run: dict[str, Any]) -> bool:
        """Wysyła powiadomienie o zakończonym przebiegu, jeśli ustawienia tego wymagają. Nie rzuca wyjątków."""
        try:
            s = self.load()
            ok = run["status"] == "ok"
            if not s.enabled or (ok and not s.on_success) or (not ok and not s.on_failure):
                return False
            if s.only_scheduled and run.get("trigger") != "schedule":
                return False
            subject, body = format_message(run, s.app_url)
            self._smtp(s).send(s.recipients, subject, body)
            return True
        except Exception:  # noqa: BLE001 - powiadomienie nie może zatrzymać workera
            log.exception("Nie udało się wysłać powiadomienia o przebiegu %s", run.get("id"))
            return False


def format_message(run: dict[str, Any], app_url: str | None = None) -> tuple[str, str]:
    ok = run["status"] == "ok"
    status = "OK" if ok else "BŁĄD"
    trigger = "harmonogram" if run.get("trigger") == "schedule" else "ręcznie"
    subject = f"[ETL Studio] {status}: {run['flow_id']} (przebieg #{run['id']})"
    lines = [
        f"Przepływ: {run['flow_id']}",
        f"Przebieg: #{run['id']} ({trigger})",
        f"Status: {status}",
        f"Start: {run.get('started_at') or '-'} (UTC)",
        f"Koniec: {run.get('finished_at') or '-'} (UTC)",
        f"Komputer: {socket.gethostname()}",
    ]
    if run.get("error"):
        lines += ["", "Błąd:", run["error"]]
    if run.get("nodes"):
        lines += ["", "Kroki:"]
        for n in run["nodes"]:
            rows = ", ".join(f"{p}={c}" for p, c in (n.get("rows_out") or {}).items()) or "-"
            lines.append(f"  {n['status']:8} {n['node']:24} wiersze: {rows}  {n.get('seconds', 0):.2f} s")
    if app_url:
        lines += ["", f"Historia przebiegów: {app_url.rstrip('/')}/"]
    return subject, "\n".join(lines)
