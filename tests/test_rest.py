import httpx
import respx

from etl_studio import Flow, run

URL = "https://api.example.com/items"


def one_node_flow(config):
    return Flow.model_validate({"id": "r", "nodes": [{"id": "api", "type": "source.rest", "config": {"url": URL, **config}}]})


@respx.mock
def test_page_pagination_and_nested_records():
    route = respx.get(URL)
    route.side_effect = [
        httpx.Response(200, json={"data": {"items": [{"id": 1, "meta": {"tag": "x"}}, {"id": 2, "meta": {"tag": "y"}}]}}),
        httpx.Response(200, json={"data": {"items": [{"id": 3, "meta": {"tag": "z"}}]}}),
        httpx.Response(200, json={"data": {"items": []}}),
    ]
    result = run(one_node_flow({"records_path": "data.items", "pagination": {"type": "page"}}), keep_outputs=True)
    assert result.ok, result.nodes[0].error
    df = result.outputs["api.out"]
    assert df["id"].to_list() == [1, 2, 3]
    assert df["meta_tag"].to_list() == ["x", "y", "z"]
    assert [c.request.url.params["page"] for c in route.calls] == ["1", "2", "3"]


@respx.mock
def test_cursor_pagination():
    route = respx.get(URL)
    route.side_effect = [
        httpx.Response(200, json={"items": [{"id": 1}], "next": "abc"}),
        httpx.Response(200, json={"items": [{"id": 2}], "next": None}),
    ]
    cfg = {"records_path": "items", "pagination": {"type": "cursor", "cursor_path": "next", "cursor_param": "after"}}
    result = run(one_node_flow(cfg), keep_outputs=True)
    assert result.outputs["api.out"]["id"].to_list() == [1, 2]
    assert route.calls[1].request.url.params["after"] == "abc"


@respx.mock
def test_retry_on_429(monkeypatch):
    monkeypatch.setattr("time.sleep", lambda s: None)
    respx.get(URL).side_effect = [
        httpx.Response(429, headers={"Retry-After": "1"}),
        httpx.Response(200, json=[{"id": 1}]),
    ]
    result = run(one_node_flow({}), keep_outputs=True)
    assert result.ok
    assert result.outputs["api.out"].height == 1


@respx.mock
def test_http_error_fails_node():
    respx.get(URL).mock(return_value=httpx.Response(404))
    result = run(one_node_flow({"retries": 0}))
    assert not result.ok
    assert "404" in result.nodes[0].error
