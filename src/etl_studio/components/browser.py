"""Przeglądarka do stron renderowanych JavaScriptem (Playwright).

Kolejność prób: ``ETL_BROWSER_PATH`` (ścieżka do chrome/msedge), Chromium zainstalowany przez
``uv run playwright install chromium``, a potem zainstalowane w systemie Chrome i Edge.
Na Windows Edge jest zawsze, więc zwykle nic nie trzeba instalować.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from contextlib import contextmanager


@contextmanager
def open_page(headers: dict[str, str], auth: tuple[str, str] | None, timeout_s: float) -> Iterator["object"]:
    try:
        from playwright.sync_api import Error, sync_playwright
    except ImportError as e:  # pragma: no cover
        raise RuntimeError("Brak pakietu playwright: uruchom 'uv sync'") from e

    with sync_playwright() as pw:
        attempts: list[dict] = []
        if os.environ.get("ETL_BROWSER_PATH"):
            attempts.append({"executable_path": os.environ["ETL_BROWSER_PATH"]})
        attempts += [{}, {"channel": "chrome"}, {"channel": "msedge"}]
        browser, errors = None, []
        for opts in attempts:
            try:
                browser = pw.chromium.launch(headless=True, **opts)
                break
            except Error as e:
                errors.append(str(e).splitlines()[0])
        if browser is None:
            raise RuntimeError(
                "Nie znaleziono przeglądarki. Zainstaluj Chromium: 'uv run playwright install chromium' "
                "albo ustaw ETL_BROWSER_PATH. Szczegóły: " + " | ".join(errors)
            )
        try:
            user_agent = headers.get("User-Agent")
            extra = {k: v for k, v in headers.items() if k.lower() != "user-agent"}
            context = browser.new_context(
                user_agent=user_agent,
                extra_http_headers=extra or None,
                http_credentials={"username": auth[0], "password": auth[1]} if auth else None,
            )
            context.set_default_timeout(timeout_s * 1000)
            yield context.new_page()
        finally:
            browser.close()
