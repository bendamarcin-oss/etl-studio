import http.server
import os
import shutil
import threading
from functools import partial

import pytest

from etl_studio import Flow, run

PAGE = """<!doctype html><html><body><div id="list"></div>
<script>
setTimeout(() => {
  document.getElementById('list').innerHTML =
    '<div class="item"><b>Alfa</b><i>1</i></div><div class="item"><b>Beta</b><i>2</i></div>';
}, 300);
</script></body></html>"""


def _browser_available() -> bool:
    if os.environ.get("ETL_BROWSER_PATH"):
        return True
    for path in ("/usr/bin/google-chrome", "/usr/bin/chromium", "/usr/bin/microsoft-edge"):
        if os.path.exists(path):
            os.environ["ETL_BROWSER_PATH"] = path
            return True
    return bool(shutil.which("google-chrome"))


@pytest.fixture
def site(tmp_path):
    (tmp_path / "index.html").write_text(PAGE)
    handler = partial(http.server.SimpleHTTPRequestHandler, directory=str(tmp_path))
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}/index.html"
    server.shutdown()


def flow(url, render_js):
    return Flow.model_validate({"id": "js", "nodes": [{"id": "web", "type": "source.web", "config": {
        "url": url, "row_selector": ".item", "render_js": render_js, "wait_for": ".item" if render_js else None,
        "fields": [{"name": "name", "selector": "b"}, {"name": "value", "selector": "i"}],
    }}]})


def test_without_js_sees_nothing(site):
    res = run(flow(site, False), keep_outputs=True)
    assert res.ok and res.outputs["web.out"].height == 0


@pytest.mark.skipif(not _browser_available(), reason="Brak przeglądarki Chrome/Chromium")
def test_with_js_renders_rows(site):
    res = run(flow(site, True), keep_outputs=True)
    assert res.ok, res.nodes[0].error
    assert res.outputs["web.out"].to_dicts() == [{"name": "Alfa", "value": "1"}, {"name": "Beta", "value": "2"}]
