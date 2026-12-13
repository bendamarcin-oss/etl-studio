"""Sekrety w Menedżerze poświadczeń Windows (tu: atrapa z interfejsem biblioteki keyring)."""

import json

import pytest
from cryptography.fernet import Fernet

from etl_studio.connections import MASK, VAULT_REF, VAULT_SERVICE, ConnectionStore


class FakeVault:
    def __init__(self):
        self.items: dict[tuple[str, str], str] = {}

    def get_password(self, service, user):
        return self.items.get((service, user))

    def set_password(self, service, user, value):
        self.items[(service, user)] = value

    def delete_password(self, service, user):
        del self.items[(service, user)]


SQL = {"kind": "sql", "dialect": "mssql", "host": "LAPTOP", "database": "EXCH", "username": "etl"}


@pytest.fixture
def vault():
    return FakeVault()


def _store(tmp_path, vault, secrets="vault", key=None):
    return ConnectionStore(tmp_path / "connections.json", key=key, secrets=secrets, vault=vault)


def test_vault_keeps_secret_out_of_file(tmp_path, vault):
    store = _store(tmp_path, vault)
    store.save("EXCH", {**SQL, "password": "tajne"})
    raw = json.loads((tmp_path / "connections.json").read_text())
    assert raw["EXCH"]["password"] == VAULT_REF
    assert vault.items == {(VAULT_SERVICE, "EXCH:password"): "tajne"}
    assert store.get("EXCH").password == "tajne"
    assert store.list_masked()["EXCH"]["password"] == MASK
    # Bez klucza i bez pliku .secret.key.
    assert not (tmp_path / ".secret.key").exists()


def test_vault_mask_keeps_and_change_replaces(tmp_path, vault):
    store = _store(tmp_path, vault)
    store.save("EXCH", {**SQL, "password": "stare"})
    store.save("EXCH", {**SQL, "password": MASK, "host": "INNY"})
    assert store.get("EXCH").password == "stare" and store.get("EXCH").host == "INNY"
    store.save("EXCH", {**SQL, "password": "nowe"})
    assert store.get("EXCH").password == "nowe"
    store.save("EXCH", {**SQL, "password": ""})
    assert not store.get("EXCH").password
    assert vault.items == {}


def test_vault_delete_removes_entry(tmp_path, vault):
    store = _store(tmp_path, vault)
    store.save("api", {"kind": "http", "base_url": "https://x", "auth": "bearer", "token": "t0k"})
    assert vault.items
    store.delete("api")
    assert vault.items == {}


def test_missing_vault_entry_has_clear_error(tmp_path, vault):
    store = _store(tmp_path, vault)
    store.save("EXCH", {**SQL, "password": "x"})
    vault.items.clear()
    with pytest.raises(ValueError, match="Menedżerze poświadczeń"):
        store.get("EXCH")


def test_migrate_file_secrets_to_vault(tmp_path, vault):
    key = Fernet.generate_key()
    old = _store(tmp_path, vault, secrets="file", key=key)
    old.save("EXCH", {**SQL, "password": "z-pliku"})
    old.save("smtp", {"kind": "smtp", "host": "smtp.gmail.com", "username": "a@b", "from_address": "a@b", "password": "app"})
    assert old.migrate_secrets() == 0  # tryb „file” niczego nie przenosi
    new = _store(tmp_path, vault, key=key)
    assert new.migrate_secrets() == 2
    raw = json.loads((tmp_path / "connections.json").read_text())
    assert {raw["EXCH"]["password"], raw["smtp"]["password"]} == {VAULT_REF}
    assert new.get("EXCH").password == "z-pliku" and new.get("smtp").password == "app"
    assert new.migrate_secrets() == 0  # drugi raz nic


def test_default_backend(monkeypatch):
    from etl_studio import connections

    monkeypatch.delenv("ETL_SECRETS", raising=False)
    monkeypatch.setattr(connections.sys, "platform", "win32")
    assert connections.default_secrets_backend() == "vault"
    monkeypatch.setenv("ETL_SECRETS", "file")
    assert connections.default_secrets_backend() == "file"
    monkeypatch.delenv("ETL_SECRETS")
    monkeypatch.setattr(connections.sys, "platform", "linux")
    assert connections.default_secrets_backend() == "file"
