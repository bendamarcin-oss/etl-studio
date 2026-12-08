import json

import pytest
from fastapi.testclient import TestClient

from etl_studio.jobs import JobStore, Runner
from etl_studio.notify import NotificationSettings, Notifier, format_message
from etl_studio.server import create_app

SENT: list[dict] = []


class FakeSMTP:
    def __init__(self, host, port, timeout=None, context=None):
        self.host, self.port, self.log = host, port, []

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def close(self):
        pass

    def starttls(self, context=None):
        self.log.append("starttls")

    def login(self, user, password):
        if password != "dobre":
            raise RuntimeError("535 bad credentials")
        self.log.append("login")

    def send_message(self, msg):
        SENT.append({"to": msg["To"], "subject": msg["Subject"], "body": msg.get_content(), "log": list(self.log)})


@pytest.fixture(autouse=True)
def fake_smtp(monkeypatch):
    SENT.clear()
    monkeypatch.setattr("smtplib.SMTP", FakeSMTP)
    monkeypatch.setattr("smtplib.SMTP_SSL", FakeSMTP)


@pytest.fixture
def notifier(tmp_path, store):
    store.save("poczta", {"kind": "smtp", "host": "smtp.test", "username": "u", "password": "dobre", "from_address": "etl@test"})
    return Notifier(tmp_path / "n.json", store)


FAILED_RUN = {"id": 7, "flow_id": "zamowienia", "status": "failed", "trigger": "schedule", "error": "[db] Timeout",
              "started_at": "2026-12-08T05:00:00Z", "finished_at": "2026-12-08T05:00:03Z",
              "nodes": [{"node": "db", "status": "failed", "rows_out": {}, "seconds": 3.0}]}


def test_settings_validation(notifier):
    with pytest.raises(ValueError, match="SMTP"):
        notifier.save(NotificationSettings(enabled=True, recipients=["a@b"]))
    with pytest.raises(ValueError, match="odbiorc"):
        notifier.save(NotificationSettings(enabled=True, smtp_connection="poczta"))
    assert notifier.save(NotificationSettings(enabled=False)).enabled is False


def test_failure_sends_success_does_not(notifier):
    notifier.save(NotificationSettings(enabled=True, smtp_connection="poczta", recipients=["marcin@test", "x@test"]))
    assert notifier.run_finished(FAILED_RUN) is True
    assert notifier.run_finished({**FAILED_RUN, "status": "ok", "error": None}) is False
    assert len(SENT) == 1
    mail = SENT[0]
    assert mail["to"] == "marcin@test, x@test"
    assert mail["subject"] == "[ETL Studio] BŁĄD: zamowienia (przebieg #7)"
    assert "[db] Timeout" in mail["body"] and mail["log"] == ["starttls", "login"]


def test_only_scheduled_and_on_success(notifier):
    notifier.save(NotificationSettings(enabled=True, smtp_connection="poczta", recipients=["a@test"],
                                       on_success=True, only_scheduled=True))
    assert notifier.run_finished({**FAILED_RUN, "trigger": "manual"}) is False
    assert notifier.run_finished({**FAILED_RUN, "status": "ok"}) is True


def test_smtp_errors_do_not_raise(notifier, store):
    store.save("poczta", {**store.list_masked()["poczta"], "password": "zle"})
    notifier.save(NotificationSettings(enabled=True, smtp_connection="poczta", recipients=["a@test"]))
    assert notifier.run_finished(FAILED_RUN) is False
    with pytest.raises(RuntimeError, match="535"):
        notifier.send_test()


def test_runner_calls_notifier(tmp_path, notifier, store):
    notifier.save(NotificationSettings(enabled=True, smtp_connection="poczta", recipients=["a@test"]))
    jobs = JobStore(f"sqlite:///{tmp_path / 'j.db'}")
    runner = Runner(jobs, tmp_path, store, on_finished=notifier.run_finished)
    jobs.enqueue("nie-ma")
    runner.run_once()
    assert len(SENT) == 1 and "nie-ma" in SENT[0]["subject"]


def test_format_message_includes_link():
    subject, body = format_message({**FAILED_RUN, "status": "ok", "error": None}, "http://127.0.0.1:8765/")
    assert subject.startswith("[ETL Studio] OK")
    assert body.endswith("http://127.0.0.1:8765/")


def test_api(tmp_path):
    client = TestClient(create_app(tmp_path, tmp_path / "none", background=False))
    client.put("/api/connections/poczta", json={"kind": "smtp", "host": "smtp.test", "username": "u",
                                                 "password": "dobre", "from_address": "etl@test"})
    assert client.post("/api/connections/poczta/test").json()["ok"] is True
    assert client.get("/api/notifications").json()["enabled"] is False
    body = {"enabled": True, "smtp_connection": "poczta", "recipients": ["a@test"]}
    assert client.put("/api/notifications", json={**body, "recipients": []}).status_code == 400
    assert client.put("/api/notifications", json=body).json()["enabled"] is True
    assert client.post("/api/notifications/test", json=body).json()["ok"] is True
    assert SENT[-1]["subject"] == "[ETL Studio] Test powiadomień"


def test_smtp_disconnect_gives_hint(monkeypatch):
    import smtplib

    import pytest

    from etl_studio.connections import SmtpConnection

    class Dropping:
        def __init__(self, *a, **k):
            raise smtplib.SMTPServerDisconnected("Connection unexpectedly closed")

    monkeypatch.setattr(smtplib, "SMTP", Dropping)
    conn = SmtpConnection(host="smtp.example.com", port=587, from_address="a@b.c")
    with pytest.raises(ConnectionError, match="port 587 = STARTTLS"):
        conn.send(["x@y.z"], "s", "b")


def test_port_465_uses_ssl(monkeypatch):
    import smtplib

    from etl_studio.connections import SmtpConnection

    used = []

    class Fake:
        def __init__(self, *a, **k):
            used.append(type(self).__name__)

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def starttls(self, **k):
            raise AssertionError("STARTTLS na 465")

        def login(self, *a):
            pass

        def send_message(self, m):
            pass

        def close(self):
            pass

    class SSLFake(Fake):
        pass

    monkeypatch.setattr(smtplib, "SMTP", Fake)
    monkeypatch.setattr(smtplib, "SMTP_SSL", SSLFake)
    SmtpConnection(host="h", port=465, security="starttls", from_address="a@b.c", username="u", password="p").send(["x@y.z"], "s", "b")
    assert used == ["SSLFake"]
