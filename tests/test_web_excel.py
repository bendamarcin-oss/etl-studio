import httpx
import polars as pl
import respx

from etl_studio import Flow, run

PAGE1 = """<html><body><div class='card'><h2>Kawa</h2><span class='price'>12,50</span><a href='/p/1'>więcej</a></div>
<div class='card'><h2>Herbata</h2><a href='/p/2'>więcej</a></div><a class='next' href='/list?page=2'>dalej</a></body></html>"""
PAGE2 = """<html><body><div class='card'><h2>Kakao</h2><span class='price'>9,00</span><a href='/p/3'>x</a></div></body></html>"""


def web_flow(**cfg):
    base = {
        "url": "https://shop.test/list",
        "row_selector": ".card",
        "fields": [
            {"name": "name", "selector": "h2"},
            {"name": "price", "selector": ".price"},
            {"name": "link", "selector": "a", "attribute": "href"},
        ],
        "next_selector": "a.next",
        "delay_s": 0,
    }
    return Flow.model_validate({"id": "w", "nodes": [{"id": "web", "type": "source.web", "config": {**base, **cfg}}]})


@respx.mock
def test_web_pages_and_fields():
    respx.get("https://shop.test/list", params={"page": "2"}).mock(return_value=httpx.Response(200, text=PAGE2))
    respx.get("https://shop.test/list").mock(return_value=httpx.Response(200, text=PAGE1))
    res = run(web_flow(), keep_outputs=True)
    assert res.ok, res.nodes[0].error
    assert res.outputs["web.out"].to_dicts() == [
        {"name": "Kawa", "price": "12,50", "link": "https://shop.test/p/1"},
        {"name": "Herbata", "price": None, "link": "https://shop.test/p/2"},
        {"name": "Kakao", "price": "9,00", "link": "https://shop.test/p/3"},
    ]


@respx.mock
def test_web_uses_http_connection(store):
    store.save("shop", {"kind": "http", "base_url": "https://shop.test", "auth": "bearer", "token": "t"})
    route = respx.get("https://shop.test/list").mock(return_value=httpx.Response(200, text=PAGE2))
    res = run(web_flow(url="list", next_selector=None, connection="shop"), connections=store, keep_outputs=True)
    assert res.ok, res.nodes[0].error
    assert route.calls[0].request.headers["Authorization"] == "Bearer t"


@respx.mock
def test_rest_uses_http_connection(store):
    store.save("api", {"kind": "http", "base_url": "https://api.test/v1", "auth": "basic", "username": "u", "password": "p"})
    route = respx.get("https://api.test/v1/items").mock(return_value=httpx.Response(200, json=[{"id": 1}]))
    flow = Flow.model_validate({"id": "r", "nodes": [{"id": "api", "type": "source.rest", "config": {"url": "items", "connection": "api"}}]})
    res = run(flow, connections=store)
    assert res.ok, res.nodes[0].error
    assert route.calls[0].request.headers["Authorization"].startswith("Basic ")


def test_excel(tmp_path):
    path = tmp_path / "d.xlsx"
    pl.DataFrame({"a": [1, 2], "b": ["x", "y"]}).write_excel(path, worksheet="Dane")
    flow = Flow.model_validate({"id": "x", "nodes": [{"id": "xl", "type": "source.excel", "config": {"path": str(path), "sheet_name": "Dane"}}]})
    res = run(flow, keep_outputs=True)
    assert res.ok, res.nodes[0].error
    assert res.outputs["xl.out"].to_dicts() == [{"a": 1, "b": "x"}, {"a": 2, "b": "y"}]
