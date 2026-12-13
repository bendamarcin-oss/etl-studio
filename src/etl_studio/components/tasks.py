"""Kroki przepływu sterowania."""

from __future__ import annotations

import glob
import re
import shutil
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator

from .. import expr
from ..component import connection_field
from ..control import Task, TaskConfig, TaskContext
from ..registry import register

VAR_NAME = r"^[A-Za-z_][A-Za-z0-9_]*$"


def flow_field(**kw: Any) -> Any:
    """Pole wskazujące zapisany przepływ; edytor pokazuje listę przepływów."""
    return Field(title=kw.pop("title", "Przepływ"), json_schema_extra={"x-flow-ref": True}, **kw)


def _params(ctx: TaskContext, extra: dict[str, Any]) -> dict[str, Any]:
    # Do uruchamianego przepływu trafiają wszystkie bieżące zmienne plus jawne parametry kroku.
    return {**ctx.variables, **extra}


@register
class RunFlowTask(Task):
    type = "task.run_flow"
    title = "Uruchom przepływ"
    description = "Uruchamia zapisany przepływ (danych albo sterowania) z parametrami."

    class Config(TaskConfig):
        flow: str = flow_field()
        parameters: dict[str, str] = Field(
            default_factory=dict, title="Parametry",
            description="Nadpisują parametry przepływu; bieżące zmienne są przekazywane automatycznie",
        )
        rows_variable: str | None = Field(
            None, title="Zmienna na liczbę wierszy", description="Ile wierszy trafiło do celów", pattern=VAR_NAME
        )

    def run(self, ctx: TaskContext) -> str | None:
        c = self.config
        result = ctx.run_flow(c.flow, _params(ctx, c.parameters))
        if c.rows_variable:
            ctx.variables[c.rows_variable] = result.rows_written
        return f"zapisano {result.rows_written} wierszy"


@register
class ExecuteSqlTask(Task):
    type = "task.sql"
    title = "Wykonaj SQL"
    description = "Wykonuje polecenie SQL; pierwszą wartość wyniku zapisuje w zmiennej."

    class Config(TaskConfig):
        connection: str = connection_field("sql")
        sql: str = Field(title="SQL", json_schema_extra={"format": "textarea"})
        result_variable: str | None = Field(
            None, title="Zmienna na wynik", description="Pierwsza kolumna pierwszego wiersza", pattern=VAR_NAME
        )

    def run(self, ctx: TaskContext) -> str | None:
        import sqlalchemy as sa

        c = self.config
        engine = ctx.connection(c.connection, "sql").engine()
        try:
            with engine.begin() as conn:
                result = conn.execute(sa.text(c.sql))
                if result.returns_rows:
                    row = result.first()
                    value = row[0] if row is not None else None
                    if c.result_variable:
                        ctx.variables[c.result_variable] = value
                    return f"wynik: {value!r}"
                if c.result_variable:
                    ctx.variables[c.result_variable] = result.rowcount
                return f"zmienione wiersze: {result.rowcount}"
        finally:
            engine.dispose()


@register
class ForEachTask(Task):
    type = "task.foreach"
    title = "Pętla „dla każdego”"
    description = "Uruchamia przepływ dla każdej wartości z listy, wiersza zapytania albo pliku."

    class Config(TaskConfig):
        source: Literal["list", "sql", "files"] = Field(
            "list", title="Po czym", description="list: wartości; sql: wiersze zapytania; files: pliki pasujące do wzorca"
        )
        items: str | None = Field(None, title="Wartości", description="Oddzielone przecinkami albo w osobnych liniach",
                                  json_schema_extra={"format": "textarea"})
        connection: str | None = connection_field("sql", required=False, title="Połączenie (dla sql)")
        query: str | None = Field(None, title="Zapytanie (dla sql)", json_schema_extra={"format": "textarea"})
        pattern: str | None = Field(None, title="Wzorzec plików (dla files)", description=r"np. D:\dane\*.csv albo dane/**/*.xlsx")
        variable: str = Field("element", title="Zmienna", description="Bieżąca wartość, dostępna jako ${zmienna}", pattern=VAR_NAME)
        flow: str = flow_field(title="Przepływ do uruchomienia")
        stop_on_error: bool = Field(True, title="Przerwij przy pierwszym błędzie")

        @model_validator(mode="after")
        def _source_fields(self):
            need = {"list": ("items",), "sql": ("connection", "query"), "files": ("pattern",)}[self.source]
            missing = [f for f in need if not getattr(self, f)]
            if missing:
                raise ValueError(f"Dla „{self.source}” uzupełnij: {', '.join(missing)}")
            return self

    def iterations(self, ctx: TaskContext) -> list[dict[str, Any]]:
        c = self.config
        if c.source == "list":
            values = [v.strip() for v in re.split(r"[,\n]", c.items or "") if v.strip()]
            return [{c.variable: v} for v in values]
        if c.source == "files":
            paths = sorted(glob.glob(c.pattern or "", recursive=True))
            return [
                {c.variable: str(Path(p).resolve()), f"{c.variable}_nazwa": Path(p).name}
                for p in paths if Path(p).is_file()
            ]
        import sqlalchemy as sa

        engine = ctx.connection(c.connection, "sql").engine()  # type: ignore[arg-type]
        try:
            with engine.connect() as conn:
                result = conn.execute(sa.text(c.query or ""))
                rows = [dict(r._mapping) for r in result]
        finally:
            engine.dispose()
        return [{**row, c.variable: next(iter(row.values()), None)} for row in rows]

    def run(self, ctx: TaskContext) -> str | None:
        c = self.config
        items = self.iterations(ctx)
        errors: list[str] = []
        for i, item in enumerate(items, 1):
            try:
                ctx.run_flow(c.flow, _params(ctx, {**item, f"{c.variable}_nr": i}))
            except Exception as e:  # noqa: BLE001
                errors.append(f"{item.get(c.variable)!r}: {e}")
                if c.stop_on_error:
                    break
        if errors:
            raise RuntimeError(f"{len(errors)} z {len(items)} iteracji z błędem. Pierwszy: {errors[0]}")
        return f"{len(items)} iteracji"


@register
class SetVariableTask(Task):
    type = "task.set_variable"
    title = "Ustaw zmienną"
    description = "Ustawia zmienną na wynik wyrażenia, np. licznik + 1 albo 'raport_' + dzien."

    class Config(TaskConfig):
        name: str = Field(title="Zmienna", pattern=VAR_NAME)
        expression: str = Field(
            title="Wyrażenie", description="np. 42, 'tekst', wiersze * 2, add_days(ostatnia, 1), today()"
        )
        remember: bool = Field(
            False, title="Zapamiętaj na następne przebiegi",
            description="Wartość zostanie zapisana, gdy cały przebieg się uda, i wczytana przy następnym",
        )

    def run(self, ctx: TaskContext) -> str | None:
        value = expr.evaluate(self.config.expression, ctx.variables)
        ctx.variables[self.config.name] = value
        if self.config.remember:
            ctx.remember(self.config.name, value)
        return f"{self.config.name} = {value!r}" + (" (zapamiętana)" if self.config.remember else "")


@register
class SendEmailTask(Task):
    type = "task.email"
    title = "Wyślij e-mail"
    description = "Wysyła wiadomość przez połączenie SMTP. Treść może zawierać ${zmienne}."

    class Config(TaskConfig):
        connection: str = connection_field("smtp")
        to: str = Field(title="Do", description="Adresy oddzielone przecinkami")
        subject: str = Field(title="Temat")
        body: str = Field("", title="Treść", json_schema_extra={"format": "textarea"})

    def run(self, ctx: TaskContext) -> str | None:
        c = self.config
        recipients = [a.strip() for a in re.split(r"[,;\s]+", c.to) if a.strip()]
        ctx.connection(c.connection, "smtp").send(recipients, c.subject, c.body)
        return f"wysłano do {', '.join(recipients)}"


@register
class FileTask(Task):
    type = "task.file"
    title = "Operacja na plikach"
    description = "Kopiuje, przenosi albo usuwa pliki pasujące do wzorca; tworzy katalog."

    class Config(TaskConfig):
        operation: Literal["copy", "move", "delete", "mkdir"] = Field("copy", title="Operacja")
        source: str = Field(title="Źródło", description=r"Plik albo wzorzec, np. D:\wejscie\*.csv (dla mkdir: katalog)")
        target: str | None = Field(None, title="Katalog docelowy", description="Dla copy i move")
        fail_if_none: bool = Field(False, title="Błąd, gdy brak plików")
        add_timestamp: bool = Field(
            False, title="Dopisz datę i godzinę do nazwy",
            description="Dla copy i move, np. raport_20261214_0830.xlsx (archiwum bez nadpisywania)",
        )

    def run(self, ctx: TaskContext) -> str | None:
        c = self.config
        if c.operation == "mkdir":
            Path(c.source).mkdir(parents=True, exist_ok=True)
            return f"katalog {c.source}"
        if c.operation in ("copy", "move") and not c.target:
            raise ValueError("Podaj katalog docelowy")
        from .sources import expand_files

        files = expand_files(c.source)
        if not files and c.fail_if_none:
            raise FileNotFoundError(f"Brak plików pasujących do {c.source}")
        if c.target:
            Path(c.target).mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("_%Y%m%d_%H%M%S")
        for f in files:
            if c.operation == "delete":
                f.unlink()
                continue
            dest = Path(c.target) / (f"{f.stem}{stamp}{f.suffix}" if c.add_timestamp else f.name)  # type: ignore[arg-type]
            if c.operation == "copy":
                shutil.copy2(f, dest)
            else:
                if dest.exists():
                    dest.unlink()  # na Windows przeniesienie na istniejący plik kończy się błędem
                shutil.move(str(f), str(dest))
        verb = {"copy": "skopiowano", "move": "przeniesiono", "delete": "usunięto"}[c.operation]
        return f"{verb} {len(files)} plików"


@register
class WaitTask(Task):
    type = "task.wait"
    title = "Pauza"
    description = "Czeka podaną liczbę sekund."

    class Config(TaskConfig):
        seconds: float = Field(5, title="Sekundy", ge=0, le=86400)

    def run(self, ctx: TaskContext) -> str | None:
        time.sleep(self.config.seconds)
        return f"{self.config.seconds:g} s"
