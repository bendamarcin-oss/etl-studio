"""Autostart ETL Studio na Windows (Harmonogram zadań) i uruchamianie w tle z logiem do pliku.

    uv run etl-studio-service install --flows D:\\ETL\\flows      # start przy logowaniu
    uv run etl-studio-service install --at-startup ...            # start z systemem (konto + hasło, PowerShell jako admin)
    uv run etl-studio-service status | start | stop | uninstall

Zadanie działa na Twoim koncie Windows, więc logowanie Windows do SQL Server działa tak samo
jak przy ręcznym uruchomieniu.
"""

from __future__ import annotations

import argparse
import json
import logging
import logging.handlers
import os
import subprocess
import sys
import urllib.request
from pathlib import Path

TASK_NAME = "ETL Studio"


def _ps_quote(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def _python_for_task() -> str:
    """pythonw.exe (bez okna konsoli), jeśli jest obok bieżącego interpretera."""
    exe = Path(sys.executable)
    pythonw = exe.with_name("pythonw.exe")
    return str(pythonw if pythonw.exists() else exe)


def install_script(python: str, workdir: str, flows: str, port: int, at_startup: bool) -> str:
    args = f'-m etl_studio.service run --flows "{flows}" --port {port}'
    lines = [
        "$ErrorActionPreference = 'Stop'",
        f"$action = New-ScheduledTaskAction -Execute {_ps_quote(python)} -Argument {_ps_quote(args)} "
        f"-WorkingDirectory {_ps_quote(workdir)}",
        "$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries "
        "-StartWhenAvailable -ExecutionTimeLimit ([TimeSpan]::Zero) -RestartCount 999 "
        "-RestartInterval (New-TimeSpan -Minutes 1) -MultipleInstances IgnoreNew",
        '$user = "$env:USERDOMAIN\\$env:USERNAME"',
    ]
    if at_startup:
        lines += [
            "$trigger = New-ScheduledTaskTrigger -AtStartup",
            "$cred = Get-Credential -UserName $user -Message 'Hasło konta Windows: zadanie ETL Studio będzie "
            "działać na tym koncie także bez zalogowania'",
            f"Register-ScheduledTask -TaskName {_ps_quote(TASK_NAME)} -Action $action -Trigger $trigger "
            "-Settings $settings -User $cred.UserName -Password $cred.GetNetworkCredential().Password "
            "-RunLevel Limited -Force | Out-Null",
        ]
    else:
        lines += [
            "$trigger = New-ScheduledTaskTrigger -AtLogOn -User $user",
            "$principal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Limited",
            f"Register-ScheduledTask -TaskName {_ps_quote(TASK_NAME)} -Action $action -Trigger $trigger "
            "-Settings $settings -Principal $principal -Force | Out-Null",
        ]
    lines.append(f"Start-ScheduledTask -TaskName {_ps_quote(TASK_NAME)}")
    return "\n".join(lines)


def _powershell(script: str, capture: bool = False) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", script],
        capture_output=capture,
        text=True,
    )


def _require_windows() -> None:
    if os.name != "nt":
        sys.exit(
            "Autostart przez Harmonogram zadań działa tylko na Windows. "
            "Na Linux/macOS użyj Dockera (docker compose up -d) albo systemd/launchd."
        )


def _check_http(port: int) -> str:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/components", timeout=3) as r:
            return f"odpowiada (HTTP {r.status}) na http://127.0.0.1:{port}"
    except Exception as e:  # noqa: BLE001
        return f"nie odpowiada na porcie {port} ({type(e).__name__})"


def setup_file_logging(flows: Path) -> Path:
    log_dir = flows / ".etl" / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    path = log_dir / "server.log"
    handler = logging.handlers.RotatingFileHandler(path, maxBytes=5_000_000, backupCount=5, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    root.addHandler(handler)
    return path


def run(flows: str, port: int, host: str) -> None:
    """Serwer bez konsoli: wszystko (także błędy uvicorn) trafia do pliku logu."""
    import uvicorn

    from .server import create_app

    flows_dir = Path(flows).resolve()
    log_path = setup_file_logging(flows_dir)
    if sys.stdout is None or sys.stderr is None:  # pythonw nie ma konsoli
        sys.stdout = sys.stderr = open(log_path.with_name("console.log"), "a", encoding="utf-8", buffering=1)  # noqa: SIM115
    logging.getLogger("etl_studio").info("Start ETL Studio: http://%s:%s, przepływy: %s", host, port, flows_dir)
    app = create_app(flows_dir)
    uvicorn.run(app, host=host, port=port, log_config=None)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="etl-studio-service", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)
    p_install = sub.add_parser("install", help="Zarejestruj autostart w Harmonogramie zadań i uruchom")
    p_install.add_argument("--flows", default="flows", help="Katalog z przepływami")
    p_install.add_argument("--port", type=int, default=8765)
    p_install.add_argument("--at-startup", action="store_true", help="Start z systemem, także bez logowania (wymaga hasła i uprawnień administratora)")
    p_install.add_argument("--print", action="store_true", help="Tylko pokaż skrypt PowerShell")
    p_status = sub.add_parser("status", help="Stan zadania i serwera")
    p_status.add_argument("--port", type=int, default=8765)
    sub.add_parser("start", help="Uruchom zadanie teraz")
    sub.add_parser("stop", help="Zatrzymaj serwer")
    sub.add_parser("uninstall", help="Usuń autostart")
    p_run = sub.add_parser("run", help="Uruchom serwer z logiem do pliku (używane przez zadanie)")
    p_run.add_argument("--flows", default="flows")
    p_run.add_argument("--port", type=int, default=8765)
    p_run.add_argument("--host", default="127.0.0.1")
    args = parser.parse_args(argv)

    if args.cmd == "run":
        run(args.flows, args.port, args.host)
        return

    if args.cmd == "install":
        flows = str(Path(args.flows).resolve())
        script = install_script(_python_for_task(), str(Path.cwd()), flows, args.port, args.at_startup)
        if args.print:
            print(script)
            return
        _require_windows()
        Path(flows).mkdir(parents=True, exist_ok=True)
        if _powershell(script).returncode != 0:
            sys.exit("Nie udało się zarejestrować zadania (dla --at-startup uruchom PowerShell jako administrator).")
        print(f"Zarejestrowano zadanie „{TASK_NAME}” i uruchomiono serwer: http://127.0.0.1:{args.port}")
        print(f"Logi: {Path(flows) / '.etl' / 'logs' / 'server.log'}")
        return

    _require_windows()
    name = _ps_quote(TASK_NAME)
    if args.cmd == "status":
        res = _powershell(
            f"$t = Get-ScheduledTask -TaskName {name} -ErrorAction SilentlyContinue; "
            f"if ($t) {{ $i = Get-ScheduledTaskInfo -TaskName {name}; "
            "@{state=\"$($t.State)\"; last=\"$($i.LastRunTime)\"; result=$i.LastTaskResult} | ConvertTo-Json }",
            capture=True,
        )
        if not res.stdout.strip():
            print(f"Zadanie „{TASK_NAME}” nie jest zarejestrowane.")
        else:
            info = json.loads(res.stdout)
            print(f"Zadanie: {info['state']}, ostatnie uruchomienie: {info['last']}, kod: {info['result']}")
        print("Serwer:", _check_http(args.port))
    elif args.cmd == "start":
        _powershell(f"Start-ScheduledTask -TaskName {name}")
        print("Uruchomiono.")
    elif args.cmd == "stop":
        _powershell(f"Stop-ScheduledTask -TaskName {name}")
        print("Zatrzymano.")
    elif args.cmd == "uninstall":
        _powershell(f"Stop-ScheduledTask -TaskName {name} -ErrorAction SilentlyContinue; "
                    f"Unregister-ScheduledTask -TaskName {name} -Confirm:$false")
        print(f"Usunięto zadanie „{TASK_NAME}”.")


if __name__ == "__main__":
    main()
