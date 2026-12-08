import os
import shutil
import signal
import socket
import subprocess
import time
from pathlib import Path

import pytest
from cryptography.fernet import Fernet

from etl_studio.connections import ConnectionStore

PG_BINS = sorted(Path("/usr/lib/postgresql").glob("*/bin/initdb"), reverse=True)


@pytest.fixture
def store(tmp_path):
    return ConnectionStore(tmp_path / "conn" / "connections.json", key=Fernet.generate_key())


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="session")
def postgres(tmp_path_factory):
    """Tymczasowy serwer PostgreSQL, jeśli są binaria (inaczej test jest pomijany)."""
    initdb = shutil.which("initdb") or (PG_BINS[0] if PG_BINS else None)
    if not initdb:
        pytest.skip("Brak PostgreSQL w systemie")
    bindir = Path(initdb).parent
    base = tmp_path_factory.mktemp("pg")
    data = base / "data"
    prefix: list[str] = []
    if os.geteuid() == 0:
        # initdb odmawia pracy jako root: uruchamiamy jako użytkownik postgres, jeśli istnieje.
        if not shutil.which("runuser") or subprocess.run(["id", "postgres"], capture_output=True).returncode:
            pytest.skip("initdb nie działa jako root")
        shutil.chown(base, "postgres")
        for parent in base.parents:
            os.chmod(parent, os.stat(parent).st_mode | 0o011) if parent != Path("/") else None
        prefix = ["runuser", "-u", "postgres", "--"]
    subprocess.run([*prefix, bindir / "initdb", "-D", data, "-U", "etl", "-A", "trust"], check=True, capture_output=True)
    port = _free_port()
    proc = subprocess.Popen(
        [*prefix, bindir / "postgres", "-D", data, "-p", str(port), "-k", str(base), "-c", "listen_addresses=127.0.0.1"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    for _ in range(50):
        with socket.socket() as s:
            if s.connect_ex(("127.0.0.1", port)) == 0:
                break
        time.sleep(0.2)
    else:
        proc.kill()
        pytest.skip("PostgreSQL nie wystartował")
    time.sleep(0.5)
    yield {"dialect": "postgresql", "host": "127.0.0.1", "port": port, "database": "postgres", "username": "etl"}
    # SIGINT = szybkie zamknięcie; SIGTERM czeka, aż klienci z puli połączeń się rozłączą.
    proc.send_signal(signal.SIGINT)
    try:
        proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait()
