"""Źródła danych."""

from __future__ import annotations

import glob
import logging
import time
from pathlib import Path
from typing import Any, Literal

import httpx
import polars as pl
from pydantic import BaseModel, Field

from ..component import Category, Component, connection_field
from ..registry import register



log = logging.getLogger("etl_studio.components")


def expand_files(pattern: str) -> list[Path]:
    """Plik albo wzorzec (*, ?, ** dla podkatalogów) -> lista plików, po nazwie."""
    if Path(pattern).is_file():
        return [Path(pattern)]
    return [Path(p) for p in sorted(glob.glob(pattern, recursive=True)) if Path(p).is_file()]


def file_column_field():
    return Field(
        None, title="Kolumna z nazwą pliku", description="Np. plik: dodaje kolumnę z nazwą pliku, z którego pochodzi wiersz"
    )


def empty_if_none_field():
    return Field(False, title="Brak plików = brak danych", description="Bez zaznaczenia brak pasujących plików jest błędem")


def read_files(pattern: str, read, file_column: str | None, empty_if_none: bool) -> pl.LazyFrame:
    """Czyta jeden albo wiele plików i skleja je (brakujące kolumny = NULL)."""
    files = expand_files(pattern)
    if not files:
        if empty_if_none:
            log.info("    brak plików pasujących do %s", pattern)
            return pl.LazyFrame()
        raise FileNotFoundError(f"Brak plików pasujących do {pattern}")
    frames = []
    for f in files:
        lf = read(str(f))
        if file_column:
            lf = lf.with_columns(pl.lit(f.name).alias(file_column))
        frames.append(lf)
    if len(files) > 1:
        log.info("    wczytano %d plików z %s", len(files), pattern)
    return frames[0] if len(frames) == 1 else pl.concat(frames, how="diagonal_relaxed")

@register
class InlineSource(Component):
    type = "source.inline"
    category = Category.SOURCE
    title = "Dane wpisane ręcznie"
    description = "Wiersze podane wprost w konfiguracji (testy, słowniki)."
    outputs = ("out",)

    class Config(BaseModel):
        rows: list[dict[str, Any]]

    def execute(self, inputs):
        return {"out": pl.DataFrame(self.config.rows).lazy()}


@register
class ExcelSource(Component):
    type = "source.excel"
    category = Category.SOURCE
    title = "Plik Excel"
    description = "Czyta arkusz z pliku .xlsx; wzorzec (np. D:\\wejscie\\*.xlsx) skleja wiele plików."
    outputs = ("out",)

    class Config(BaseModel):
        path: str = Field(title="Plik albo wzorzec", description=r"np. D:\dane\raport.xlsx albo D:\wejscie\*.xlsx")
        sheet_name: str | None = Field(None, title="Arkusz", description="Puste = pierwszy arkusz")
        has_header: bool = Field(True, title="Pierwszy wiersz to nagłówki")
        skip_rows: int = Field(0, ge=0, title="Pomiń wiersze na górze", description="Np. 3, gdy nagłówki są w 4. wierszu")
        file_column: str | None = file_column_field()
        empty_if_none: bool = empty_if_none_field()

    def execute(self, inputs):
        c = self.config

        def read(path: str) -> pl.LazyFrame:
            options = {"header_row": c.skip_rows} if c.skip_rows else None
            if options and not c.has_header:
                options = {"header_row": None, "skip_rows": c.skip_rows}
            df = pl.read_excel(path, sheet_name=c.sheet_name, has_header=c.has_header, read_options=options)
            return df.lazy()

        return {"out": read_files(c.path, read, c.file_column, c.empty_if_none)}


@register
class CsvSource(Component):
    type = "source.csv"
    category = Category.SOURCE
    title = "Plik CSV"
    description = "Czyta plik CSV; wzorzec (np. D:\\wejscie\\*.csv) skleja wiele plików."
    outputs = ("out",)

    class Config(BaseModel):
        path: str = Field(title="Plik albo wzorzec", description=r"np. D:\dane\plik.csv albo D:\wejscie\*.csv")
        separator: str = Field(",", title="Separator", description="Np. , albo ; (pliki z polskiego Excela)")
        has_header: bool = Field(True, title="Pierwszy wiersz to nagłówki")
        encoding: Literal["utf8", "utf8-lossy"] = Field("utf8", title="Kodowanie")
        file_column: str | None = file_column_field()
        empty_if_none: bool = empty_if_none_field()

    def execute(self, inputs):
        c = self.config

        def read(path: str) -> pl.LazyFrame:
            return pl.scan_csv(path, separator=c.separator, has_header=c.has_header, encoding=c.encoding)

        return {"out": read_files(c.path, read, c.file_column, c.empty_if_none)}


class Pagination(BaseModel):
    model_config = {"title": "Paginacja"}

    type: Literal["none", "page", "cursor"] = "none"
    # page: ?page=1,2,3... aż do pustej strony
    page_param: str = "page"
    start_page: int = 1
    # cursor: kursor odczytany z odpowiedzi i wysłany jako parametr
    cursor_path: str | None = Field(None, description="Ścieżka do kursora w JSON, np. 'meta.next'")
    cursor_param: str = "cursor"
    max_pages: int = Field(1000, ge=1)


def _dig(data: Any, path: str | None) -> Any:
    if not path:
        return data
    for key in path.split("."):
        if data is None:
            return None
        data = data[int(key)] if isinstance(data, list) else data.get(key)
    return data


@register
class RestSource(Component):
    type = "source.rest"
    category = Category.SOURCE
    title = "REST API (JSON)"
    description = "Pobiera rekordy z API JSON, z paginacją i ponowieniami."
    outputs = ("out",)

    class Config(BaseModel):
        url: str = Field(description="Pełny adres albo ścieżka względem adresu bazowego połączenia")
        connection: str | None = connection_field("http", required=False)
        method: Literal["GET", "POST"] = "GET"
        headers: dict[str, str] = Field(default_factory=dict)
        params: dict[str, Any] = Field(default_factory=dict)
        body: dict[str, Any] | None = None
        records_path: str | None = Field(None, description="Ścieżka do listy rekordów, np. 'data.items'")
        pagination: Pagination = Field(default_factory=Pagination)
        timeout_s: float = 30.0
        retries: int = Field(3, ge=0)
        empty_on_404: bool = Field(
            False, title="404 = brak danych",
            description="Odpowiedź 404 (np. NBP: brak tabeli w zakresie dat) daje pusty wynik zamiast błędu",
        )

    # Podmieniane w testach.
    client_factory = staticmethod(lambda timeout: httpx.Client(timeout=timeout))

    def _request(self, client: httpx.Client, params: dict[str, Any]) -> Any:
        c = self.config
        url, headers, auth = c.url, dict(c.headers), None
        if c.connection:
            conn = self.context.connection(c.connection, "http")
            url, headers, auth = conn.resolve(c.url), {**conn.request_headers(), **headers}, conn.basic_auth()
        delay = 1.0
        for attempt in range(c.retries + 1):
            resp = client.request(c.method, url, headers=headers, params=params, json=c.body, auth=auth)
            log.info("    %s %s → %s", c.method, resp.url, resp.status_code)
            if resp.status_code == 404 and c.empty_on_404:
                log.info("    404 traktowane jako brak danych")
                return None
            retryable = resp.status_code == 429 or resp.status_code >= 500
            if not retryable or attempt == c.retries:
                resp.raise_for_status()
                return resp.json()
            wait = float(resp.headers.get("Retry-After", delay))
            time.sleep(min(wait, 60.0))
            delay *= 2
        raise AssertionError("unreachable")

    def _records(self) -> list[dict[str, Any]]:
        c, p = self.config, self.config.pagination
        records: list[dict[str, Any]] = []
        params = dict(c.params)
        page = p.start_page
        with self.client_factory(c.timeout_s) as client:
            for _ in range(p.max_pages):
                if p.type == "page":
                    params[p.page_param] = page
                data = self._request(client, params)
                batch = _dig(data, c.records_path)
                if batch is None:
                    batch = []
                if isinstance(batch, dict):
                    batch = [batch]
                records.extend(batch)
                if p.type == "none":
                    break
                if p.type == "page":
                    if not batch:
                        break
                    page += 1
                elif p.type == "cursor":
                    cursor = _dig(data, p.cursor_path)
                    if not cursor or not batch:
                        break
                    params[p.cursor_param] = cursor
        return records

    def execute(self, inputs):
        records = self._records()
        df = pl.json_normalize(records, separator="_") if records else pl.DataFrame()
        return {"out": df.lazy()}
