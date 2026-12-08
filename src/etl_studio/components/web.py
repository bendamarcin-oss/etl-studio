"""Źródło WWW: wyciąganie danych ze stron HTML selektorami CSS."""

from __future__ import annotations

import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from urllib.parse import urljoin

import httpx
import polars as pl
from pydantic import BaseModel, Field
from selectolax.lexbor import LexborHTMLParser

from ..component import Category, Component, connection_field
from ..registry import register


class WebField(BaseModel):
    model_config = {"title": "Kolumna"}

    name: str = Field(title="Kolumna")
    selector: str = Field(title="Selektor CSS", description="Względem wiersza, np. .price")
    attribute: str | None = Field(None, title="Atrybut", description="Puste = tekst elementu, np. href")


@register
class WebSource(Component):
    type = "source.web"
    category = Category.SOURCE
    title = "Strona WWW"
    description = "Wiersz = element pasujący do selektora; kolumny = selektory wewnątrz wiersza."
    outputs = ("out",)

    class Config(BaseModel):
        url: str = Field(title="Adres strony")
        row_selector: str = Field(title="Selektor wiersza", description="np. table.products tr, .card")
        fields: list[WebField] = Field(title="Kolumny", min_length=1)
        next_selector: str | None = Field(
            None, title="Selektor „następna strona”", description="Link do kolejnej strony, np. a.next"
        )
        max_pages: int = Field(10, ge=1, title="Maks. liczba stron")
        delay_s: float = Field(1.0, ge=0, title="Przerwa między stronami (s)")
        headers: dict[str, str] = Field(
            default_factory=lambda: {"User-Agent": "etl-studio/0.1"}, title="Nagłówki"
        )
        connection: str | None = connection_field("http", required=False)
        timeout_s: float = Field(30.0, title="Limit czasu (s)")
        render_js: bool = Field(
            False,
            title="Renderuj JavaScript",
            description="Dla stron, które ładują dane skryptami. Używa przeglądarki (Chromium, Chrome albo Edge).",
        )
        wait_for: str | None = Field(
            None, title="Czekaj na element", description="Selektor CSS, który musi się pojawić (tylko z JavaScriptem)"
        )

    client_factory = staticmethod(lambda timeout: httpx.Client(timeout=timeout, follow_redirects=True))

    def execute(self, inputs):
        c = self.config
        headers, auth, url = dict(c.headers), None, c.url
        if c.connection:
            conn = self.context.connection(c.connection, "http")
            headers = {**conn.request_headers(), **headers}
            auth = conn.basic_auth()
            url = conn.resolve(url)

        rows: list[dict[str, str | None]] = []
        seen: set[str] = set()
        with self._fetcher(headers, auth) as fetch:
            for page in range(c.max_pages):
                if url in seen:
                    break
                seen.add(url)
                if page and c.delay_s:
                    time.sleep(c.delay_s)
                tree = LexborHTMLParser(fetch(url))
                for node in tree.css(c.row_selector):
                    row = {}
                    for f in c.fields:
                        el = node.css_first(f.selector)
                        if el is None:
                            row[f.name] = None
                        elif f.attribute:
                            value = el.attributes.get(f.attribute)
                            if value and f.attribute in ("href", "src"):
                                value = urljoin(url, value)
                            row[f.name] = value
                        else:
                            row[f.name] = el.text(strip=True)
                    rows.append(row)
                if not c.next_selector:
                    break
                nxt = tree.css_first(c.next_selector)
                href = nxt.attributes.get("href") if nxt else None
                if not href:
                    break
                url = urljoin(url, href)

        schema = {f.name: pl.String for f in c.fields}
        return {"out": pl.DataFrame(rows, schema=schema).lazy()}


    @contextmanager
    def _fetcher(self, headers: dict[str, str], auth: tuple[str, str] | None) -> Iterator[Callable[[str], str]]:
        c = self.config
        if not c.render_js:
            with self.client_factory(c.timeout_s) as client:

                def fetch(url: str) -> str:
                    resp = client.get(url, headers=headers, auth=auth)
                    resp.raise_for_status()
                    return resp.text

                yield fetch
            return

        from .browser import open_page

        with open_page(headers=headers, auth=auth, timeout_s=c.timeout_s) as page:

            def fetch(url: str) -> str:
                resp = page.goto(url, wait_until="networkidle")
                if resp is not None and resp.status >= 400:
                    raise RuntimeError(f"Strona {url} odpowiedziała {resp.status}")
                if c.wait_for:
                    page.wait_for_selector(c.wait_for)
                return page.content()

            yield fetch
