import logging

from etl_studio.service import install_script, setup_file_logging


def test_install_script_at_logon():
    s = install_script(r"C:\app\.venv\Scripts\pythonw.exe", r"D:\ETL\etl-studio", r"D:\ETL\it's flows", 8765, False)
    assert "-AtLogOn -User $user" in s and "-LogonType Interactive" in s
    assert r"-Execute 'C:\app\.venv\Scripts\pythonw.exe'" in s
    assert "--flows \"D:\\ETL\\it''s flows\" --port 8765" in s  # apostrof podwojony w PowerShell
    assert "Get-Credential" not in s and s.endswith("Start-ScheduledTask -TaskName 'ETL Studio'")


def test_install_script_at_startup_asks_for_password():
    s = install_script("py.exe", "C:\\w", "C:\\f", 5050, True)
    assert "-AtStartup" in s and "Get-Credential" in s and "--port 5050" in s


def test_file_logging(tmp_path):
    path = setup_file_logging(tmp_path)
    logging.getLogger("etl_studio.test").info("zażółć")
    for h in logging.getLogger().handlers:
        h.flush()
    assert "zażółć" in path.read_text(encoding="utf-8")
    logging.getLogger().handlers = [h for h in logging.getLogger().handlers if getattr(h, "baseFilename", "") != str(path)]
