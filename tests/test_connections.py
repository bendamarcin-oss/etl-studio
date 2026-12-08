import json

import pytest

from etl_studio.connections import MASK, RunContext


def test_secrets_encrypted_masked_and_kept(store):
    store.save("api", {"kind": "http", "base_url": "https://x.test", "auth": "bearer", "token": "s3cret"})
    raw = json.loads(store.path.read_text())
    assert "s3cret" not in store.path.read_text()
    assert raw["api"]["token"] != "s3cret"
    assert store.list_masked()["api"]["token"] == MASK
    assert store.get("api").token == "s3cret"
    # zapis z maską nie zmienia sekretu
    store.save("api", {**store.list_masked()["api"], "base_url": "https://y.test"})
    conn = store.get("api")
    assert conn.token == "s3cret" and conn.base_url == "https://y.test"
    assert conn.request_headers()["Authorization"] == "Bearer s3cret"


def test_bad_name_and_kind(store):
    with pytest.raises(ValueError):
        store.save("../x", {"kind": "http", "base_url": "https://x"})
    store.save("db", {"kind": "sql", "dialect": "sqlite", "database": ":memory:"})
    with pytest.raises(ValueError, match="typu 'sql'"):
        RunContext(store).connection("db", "http")
    store.delete("db")
    assert store.names() == []


def test_http_resolve():
    from etl_studio.connections import HttpConnection

    c = HttpConnection(base_url="https://api.test/v1/", auth="api_key", api_key="k")
    assert c.resolve("orders") == "https://api.test/v1/orders"
    assert c.resolve("https://other.test/a") == "https://other.test/a"
    assert c.request_headers() == {"X-API-Key": "k"}
