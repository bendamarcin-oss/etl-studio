"""Źródła danych."""

from __future__ import annotations

import logging

import time
from typing import Any, Literal

import httpx
import polars as pl
from pydantic import BaseModel, Field

from ..component import Category, Component, connection_field
from ..registry import register



log = logging.getLogger("etl_studio.components")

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
    outputs = ("out",)

    class Config(BaseModel):
        path: str = Field(title="Ścieżka do pliku .xlsx")
        sheet_name: str | None = Field(None, title="Arkusz", description="Puste = pierwszy arkusz")
        has_header: bool = Field(True, title="Pierwszy wiersz to nagłówki")

    def execute(self, inputs):
        c = self.config
        df = pl.read_excel(c.path, sheet_name=c.sheet_name, has_header=c.has_header)
        return {"out": df.lazy()}


@register
class CsvSource(Component):
    type = "source.csv"
    category = Category.SOURCE
    title = "Plik CSV"
    outputs = ("out",)

    class Config(BaseModel):
        path: str
        separator: str = ","
        has_header: bool = True
        encoding: Literal["utf8", "utf8-lossy"] = "utf8"

    def execute(self, inputs):
        c = self.config
        return {
            "out": pl.scan_csv(
                c.path, separator=c.separator, has_header=c.has_header, encoding=c.encoding
            )
        }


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
