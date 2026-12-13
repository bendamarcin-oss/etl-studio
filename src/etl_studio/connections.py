"""Menedżer połączeń: dane dostępu zapisane raz i używane w wielu przepływach.

Sekrety (hasła, tokeny) trafiają do Menedżera poświadczeń Windows (biblioteka keyring),
a w pliku połączeń zostaje tylko znacznik. Na innych systemach, albo z ``ETL_SECRETS=file``,
są szyfrowane kluczem Fernet z ``ETL_SECRET_KEY`` albo z pliku ``.secret.key`` obok pliku połączeń.
Sekrety zapisane wcześniej w pliku są przenoszone do Menedżera przy starcie (``migrate_secrets``).
"""

from __future__ import annotations

import json
import logging
import os
import re
import sys
from pathlib import Path
from typing import Annotated, Any, Literal, Union

from cryptography.fernet import Fernet, InvalidToken
from pydantic import BaseModel, Field, TypeAdapter

log = logging.getLogger("etl_studio.connections")

MASK = "********"
VAULT_REF = "@credman"  # sekret jest w Menedżerze poświadczeń Windows
VAULT_SERVICE = "ETL Studio"
SECRET_FIELDS = ("password", "token", "api_key")
_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")

SQL_DRIVERS = {"postgresql": "postgresql+psycopg", "mssql": "mssql+pymssql", "sqlite": "sqlite"}


class SqlConnection(BaseModel):
    kind: Literal["sql"] = "sql"
    dialect: Literal["postgresql", "mssql", "sqlite"] = Field(title="Baza danych")
    host: str | None = Field(None, title="Host", description="np. localhost, SERWER albo LAPTOP\\SQLEXPRESS")
    port: int | None = Field(None, title="Port")
    database: str = Field(title="Baza (dla SQLite: ścieżka do pliku)")
    mssql_driver: Literal["odbc", "pymssql"] = Field(
        "odbc",
        title="Sterownik SQL Server",
        description="ODBC: logowanie Windows i nazwane instancje (wymaga sterownika ODBC Microsoft). pymssql: tylko login SQL.",
    )
    windows_auth: bool = Field(
        False, title="Logowanie Windows (SQL Server, ODBC)", description="Bez użytkownika i hasła, kontem Windows"
    )
    trust_server_certificate: bool = Field(
        True, title="Ufaj certyfikatowi serwera (SQL Server)", description="Potrzebne dla lokalnych serwerów bez certyfikatu"
    )
    odbc_driver: str | None = Field(
        None, title="Nazwa sterownika ODBC", description="Puste = wykryj automatycznie (18, 17, …)"
    )
    username: str | None = Field(None, title="Użytkownik")
    password: str | None = Field(None, title="Hasło", json_schema_extra={"format": "password"})
    options: dict[str, str] = Field(default_factory=dict, title="Dodatkowe parametry URL")

    def url(self):
        from sqlalchemy import URL

        if self.dialect == "sqlite":  # SQLite: tylko ścieżka do pliku
            return URL.create("sqlite", database=self.database, query=self.options)
        if self.dialect == "mssql" and self.mssql_driver == "odbc":
            return URL.create("mssql+pyodbc", query={"odbc_connect": self.odbc_connection_string()})
        return URL.create(
            SQL_DRIVERS[self.dialect],
            username=self.username,
            password=self.password,
            host=self.host,
            port=self.port,
            database=self.database,
            query=self.options,
        )

    def odbc_connection_string(self, available: list[str] | None = None) -> str:
        """Łańcuch połączenia ODBC dla SQL Server (logowanie Windows albo SQL, nazwane instancje)."""
        driver = self.odbc_driver or pick_odbc_driver(available)
        server = self.host or "localhost"
        if self.port:
            server = f"{server},{self.port}"
        parts = [f"DRIVER={{{driver}}}", f"SERVER={server}", f"DATABASE={self.database}"]
        if self.windows_auth:
            parts.append("Trusted_Connection=yes")
        else:
            parts += [f"UID={self.username or ''}", f"PWD={{{(self.password or '').replace('}', '}}')}}}"]
        if self.trust_server_certificate:
            parts.append("TrustServerCertificate=yes")
        parts += [f"{k}={v}" for k, v in self.options.items()]
        return ";".join(parts)

    def engine(self):
        from sqlalchemy import create_engine

        return create_engine(self.url())


ODBC_PREFERENCE = ("ODBC Driver 18 for SQL Server", "ODBC Driver 17 for SQL Server", "ODBC Driver 13 for SQL Server", "SQL Server Native Client 11.0", "SQL Server")


def pick_odbc_driver(available: list[str] | None = None) -> str:
    if available is None:
        try:
            import pyodbc
        except ImportError as e:
            raise RuntimeError(
                "Sterownik ODBC niedostępny (brak biblioteki ODBC). Na Linux zainstaluj unixODBC, "
                "albo wybierz sterownik pymssql."
            ) from e
        available = pyodbc.drivers()
    for name in ODBC_PREFERENCE:
        if name in available:
            return name
    raise RuntimeError(
        "Nie znaleziono sterownika ODBC dla SQL Server. Zainstaluj „ODBC Driver 18 for SQL Server” ze strony "
        "https://learn.microsoft.com/sql/connect/odbc/download-odbc-driver-for-sql-server "
        f"albo wybierz sterownik pymssql. Zainstalowane sterowniki: {', '.join(available) or 'brak'}"
    )


class HttpConnection(BaseModel):
    kind: Literal["http"] = "http"
    base_url: str = Field(title="Adres bazowy", description="np. https://api.example.com/v1")
    auth: Literal["none", "bearer", "basic", "api_key"] = Field("none", title="Uwierzytelnianie")
    username: str | None = Field(None, title="Użytkownik (basic)")
    password: str | None = Field(None, title="Hasło (basic)", json_schema_extra={"format": "password"})
    token: str | None = Field(None, title="Token (bearer)", json_schema_extra={"format": "password"})
    api_key: str | None = Field(None, title="Klucz API", json_schema_extra={"format": "password"})
    api_key_header: str = Field("X-API-Key", title="Nagłówek klucza API")
    headers: dict[str, str] = Field(default_factory=dict, title="Dodatkowe nagłówki")

    def request_headers(self) -> dict[str, str]:
        h = dict(self.headers)
        if self.auth == "bearer" and self.token:
            h["Authorization"] = f"Bearer {self.token}"
        elif self.auth == "api_key" and self.api_key:
            h[self.api_key_header] = self.api_key
        return h

    def basic_auth(self) -> tuple[str, str] | None:
        if self.auth == "basic" and self.username:
            return (self.username, self.password or "")
        return None

    def resolve(self, url: str) -> str:
        if url.startswith(("http://", "https://")):
            return url
        return self.base_url.rstrip("/") + "/" + url.lstrip("/")


class SmtpConnection(BaseModel):
    """Serwer poczty do powiadomień."""

    kind: Literal["smtp"] = "smtp"
    host: str = Field(title="Serwer SMTP", description="np. smtp.gmail.com, smtp.office365.com")
    port: int = Field(587, title="Port")
    security: Literal["starttls", "ssl", "none"] = Field("starttls", title="Szyfrowanie")
    username: str | None = Field(None, title="Użytkownik")
    password: str | None = Field(
        None, title="Hasło", description="Dla Gmaila: hasło aplikacji", json_schema_extra={"format": "password"}
    )
    from_address: str = Field(title="Nadawca (adres e-mail)")

    def open(self, timeout: int = 30):
        """Połączenie z serwerem po szyfrowaniu i logowaniu. Błędy z podpowiedzią po polsku."""
        import smtplib
        import ssl

        ctx = ssl.create_default_context()
        # Port 465 to zawsze SSL od pierwszego bajtu; STARTTLS na nim kończy się zerwaniem połączenia.
        security = "ssl" if self.port == 465 and self.security == "starttls" else self.security
        try:
            if security == "ssl":
                server = smtplib.SMTP_SSL(self.host, self.port, timeout=timeout, context=ctx)
            else:
                server = smtplib.SMTP(self.host, self.port, timeout=timeout)
            try:
                if security == "starttls":
                    server.starttls(context=ctx)
                if self.username:
                    server.login(self.username, self.password or "")
            except BaseException:
                server.close()
                raise
            return server
        except smtplib.SMTPServerDisconnected as e:
            raise ConnectionError(
                f"Serwer {self.host}:{self.port} zerwał połączenie ({e}). Zwykle to niezgodność portu i szyfrowania: "
                "port 587 = STARTTLS, port 465 = SSL. Sprawdź też, czy antywirus lub firma nie blokuje poczty wychodzącej."
            ) from e
        except smtplib.SMTPAuthenticationError as e:
            raise ConnectionError(
                f"Serwer odrzucił login lub hasło ({e.smtp_code}). Gmail i Outlook z weryfikacją dwuetapową "
                "wymagają hasła aplikacji zamiast zwykłego hasła."
            ) from e
        except smtplib.SMTPNotSupportedError as e:
            raise ConnectionError(
                "Serwer nie obsługuje STARTTLS na tym porcie: spróbuj szyfrowania SSL (port 465) albo „none”."
            ) from e

    def send(self, to: list[str], subject: str, body: str) -> None:
        from email.message import EmailMessage

        msg = EmailMessage()
        msg["From"] = self.from_address
        msg["To"] = ", ".join(to)
        msg["Subject"] = subject
        msg.set_content(body)
        with self.open() as server:
            server.send_message(msg)

Connection = Annotated[Union[SqlConnection, HttpConnection, SmtpConnection], Field(discriminator="kind")]
_adapter: TypeAdapter[Connection] = TypeAdapter(Connection)


def connection_schemas() -> dict[str, Any]:
    return {
        "sql": SqlConnection.model_json_schema(),
        "http": HttpConnection.model_json_schema(),
        "smtp": SmtpConnection.model_json_schema(),
    }


def default_secrets_backend() -> str:
    """``vault`` (Menedżer poświadczeń Windows) albo ``file`` (szyfrowanie kluczem z pliku)."""
    choice = os.environ.get("ETL_SECRETS", "").strip().lower()
    if choice in ("vault", "file"):
        return choice
    return "vault" if sys.platform == "win32" else "file"


class ConnectionStore:
    """Połączenia w pliku JSON; sekrety w Menedżerze poświadczeń Windows albo zaszyfrowane w pliku."""

    def __init__(
        self, path: str | Path, key: str | bytes | None = None, secrets: str | None = None, vault: Any = None
    ):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._key = key
        self._fernet_obj: Fernet | None = None
        self.secrets = secrets or default_secrets_backend()
        # ``vault``: obiekt z get_password/set_password/delete_password (domyślnie moduł keyring).
        self._vault = vault

    @property
    def vault(self):
        if self._vault is None:
            import keyring

            self._vault = keyring
        return self._vault

    @property
    def _fernet(self) -> Fernet:
        # Klucz (i plik .secret.key) jest potrzebny tylko w trybie „file” albo do odczytu starych sekretów.
        if self._fernet_obj is None:
            self._fernet_obj = Fernet(self._key or os.environ.get("ETL_SECRET_KEY") or self._key_file())
        return self._fernet_obj

    def _key_file(self) -> bytes:
        kf = self.path.parent / ".secret.key"
        if not kf.exists():
            kf.write_bytes(Fernet.generate_key())
            kf.chmod(0o600)
        return kf.read_bytes().strip()

    @staticmethod
    def vault_user(name: str, field: str) -> str:
        return f"{name}:{field}"

    def describe_secrets(self) -> str:
        return "Menedżer poświadczeń Windows" if self.secrets == "vault" else "plik zaszyfrowany kluczem (.etl/.secret.key)"

    def _read(self) -> dict[str, dict[str, Any]]:
        if not self.path.exists():
            return {}
        return json.loads(self.path.read_text(encoding="utf-8"))

    def _write(self, data: dict[str, dict[str, Any]]) -> None:
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
        tmp.replace(self.path)

    def names(self) -> list[str]:
        return sorted(self._read())

    def _reveal(self, name: str, field: str, stored: str) -> str:
        if stored == VAULT_REF:
            value = self.vault.get_password(VAULT_SERVICE, self.vault_user(name, field))
            if value is None:
                raise ValueError(
                    f"Brak sekretu {field!r} połączenia {name!r} w Menedżerze poświadczeń Windows "
                    "(wpisz go ponownie w edytorze połączenia)"
                )
            return value
        try:
            return self._fernet.decrypt(stored.encode()).decode()
        except InvalidToken:
            raise ValueError(f"Nie można odszyfrować sekretu połączenia {name!r} (inny klucz?)") from None

    def _protect(self, name: str, field: str, value: str) -> str:
        if self.secrets == "vault":
            self.vault.set_password(VAULT_SERVICE, self.vault_user(name, field), value)
            return VAULT_REF
        return self._fernet.encrypt(value.encode()).decode()

    def _forget(self, name: str, field: str) -> None:
        try:
            self.vault.delete_password(VAULT_SERVICE, self.vault_user(name, field))
        except Exception:  # noqa: BLE001 - brak wpisu albo brak Menedżera
            pass

    def get(self, name: str) -> SqlConnection | HttpConnection | SmtpConnection:
        raw = self._read().get(name)
        if raw is None:
            raise KeyError(f"Nie ma połączenia {name!r}")
        raw = dict(raw)
        for f in SECRET_FIELDS:
            if raw.get(f):
                raw[f] = self._reveal(name, f, raw[f])
        return _adapter.validate_python(raw)

    def list_masked(self) -> dict[str, dict[str, Any]]:
        out = {}
        for name, raw in self._read().items():
            out[name] = {k: (MASK if k in SECRET_FIELDS and v else v) for k, v in raw.items()}
        return out

    def save(self, name: str, data: dict[str, Any]) -> None:
        if not _NAME.match(name):
            raise ValueError("Niepoprawna nazwa połączenia (litery, cyfry, - i _)")
        all_ = self._read()
        old = all_.get(name, {})
        data = dict(data)
        for f in SECRET_FIELDS:
            if data.get(f) == MASK:  # bez zmiany sekretu
                data[f] = old.get(f)
                continue
            if data.get(f):
                data[f] = self._protect(name, f, str(data[f]))
            elif old.get(f) == VAULT_REF:
                self._forget(name, f)  # sekret usunięty w formularzu
        # walidacja bez sekretów (w pliku jest znacznik albo szyfrogram, typ to dalej str)
        model = _adapter.validate_python(data)
        all_[name] = model.model_dump(exclude_none=True)
        self._write(all_)

    def delete(self, name: str) -> None:
        all_ = self._read()
        raw = all_.pop(name, None)
        if raw is None:
            raise KeyError(f"Nie ma połączenia {name!r}")
        for f in SECRET_FIELDS:
            if raw.get(f) == VAULT_REF:
                self._forget(name, f)
        self._write(all_)

    def migrate_secrets(self) -> int:
        """Tryb „vault”: przenosi sekrety zaszyfrowane w pliku do Menedżera poświadczeń. Zwraca ich liczbę."""
        if self.secrets != "vault":
            return 0
        all_ = self._read()
        moved = 0
        for name, raw in all_.items():
            for f in SECRET_FIELDS:
                stored = raw.get(f)
                if stored and stored != VAULT_REF:
                    raw[f] = self._protect(name, f, self._reveal(name, f, stored))
                    moved += 1
        if moved:
            self._write(all_)
            log.info("Przeniesiono %d sekretów połączeń do Menedżera poświadczeń Windows", moved)
        return moved


class RunContext:
    """Kontekst przebiegu przekazywany komponentom."""

    def __init__(self, connections: ConnectionStore | None = None):
        self._connections = connections

    def connection(self, name: str, kind: str):
        if self._connections is None:
            raise ValueError("Brak menedżera połączeń w tym uruchomieniu")
        conn = self._connections.get(name)
        if conn.kind != kind:
            raise ValueError(f"Połączenie {name!r} jest typu {conn.kind!r}, oczekiwano {kind!r}")
        return conn
