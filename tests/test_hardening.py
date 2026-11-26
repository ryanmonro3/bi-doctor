"""Small hardening checks: program paths, crash event source, guard file, report copy."""

import os
import subprocess
from datetime import UTC, datetime

import pytest

from bidoctor.core import winpaths


def test_programs_are_started_from_the_windows_folder(monkeypatch):
    monkeypatch.setenv("SYSTEMROOT", r"D:\Win")
    assert winpaths.system32("wevtutil.exe") == r"D:\Win\System32\wevtutil.exe"
    assert winpaths.powershell() == r"D:\Win\System32\WindowsPowerShell\v1.0\powershell.exe"
    assert winpaths.explorer() == r"D:\Win\explorer.exe"


def test_no_program_is_started_by_bare_name():
    import re
    from pathlib import Path

    src = Path(__file__).resolve().parents[1] / "src" / "bidoctor"
    bare = re.compile(r'\[\s*"(powershell|wevtutil|explorer|schtasks|taskkill|icacls)(\.exe)?"')
    hits = [f"{p.name}" for p in src.rglob("*.py") if bare.search(p.read_text(encoding="utf-8"))]
    assert hits == []


def test_crash_events_from_another_source_are_ignored():
    from bidoctor.discovery.events import Event, interpret
    from bidoctor.monitor.collectors.winevents import classify

    data = {"AppName": "BlueIris.exe", "AppVersion": "6.1.6.2", "ModuleName": "BlueIris.exe",
            "ExceptionCode": "0xc0000005", "FaultingOffset": "0x1234"}  # fmt: skip
    t = datetime(2026, 11, 25, 12, 0, tzinfo=UTC)

    def ev(provider):
        return Event("Application", provider, 1000, 1, t, data, (), 2)

    assert classify(ev("Application Error"))[0] == "crash"
    assert classify(ev("EventCreate")) is None  # anyone can write event 1000 with eventcreate
    assert len(interpret([ev("Application Error"), ev("EventCreate")]).crashes) == 1


def test_login_guard_writes_the_whole_file(tmp_path):
    from bidoctor.api.client import LoginGuard

    g = LoginGuard(tmp_path / "api-login.json")
    g._write({"failures": 1, "last": 0})
    assert (tmp_path / "api-login.json").exists()
    assert not list(tmp_path.glob("*.tmp"))


@pytest.mark.skipif(os.name != "nt", reason="junctions are Windows only")
def test_report_copy_refuses_a_junction(tmp_path, monkeypatch):
    from bidoctor.core.open_report import view_copy

    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "user"))
    report = tmp_path / "reports" / "scan-1" / "findings.html"
    report.parent.mkdir(parents=True)
    report.write_text("<html></html>")
    (tmp_path / "user" / "bi-doctor").mkdir(parents=True)
    target = tmp_path / "elsewhere"
    target.mkdir()
    subprocess.run(["cmd", "/c", "mklink", "/J", str(tmp_path / "user" / "bi-doctor" / "view"),
                    str(target)], check=True, capture_output=True)  # fmt: skip
    with pytest.raises(OSError, match="is a link"):
        view_copy(report)
    assert not any(target.iterdir())


def test_scanner_catches_url_credentials_profile_paths_and_bracketed_addresses():
    from bidoctor.core.pii import scan_text

    def cats(text):
        return [f.category for f in scan_text(text)]

    real_host = ".".join(["93", "184", "216", "34"])  # built here so this file stays clean
    assert cats(f"rtsp://admin:hunter2@{real_host}:554/live") == ["ip-address", "url-credentials"]
    assert cats("rtsp://admin:hunter2@192.0.2.5:554/live") == []  # documentation address
    assert cats("http://user:pass@example.com/x") == []
    assert cats("opened C:\\Users\\" + "jsmith" + "\\AppData\\Local\\x") == ["user-folder"]
    assert cats(r"C:\Users\Public\Documents and C:\Users\<name>\x") == []
    assert cats(f"connected from ({real_host})") == ["ip-address"]
    assert cats("Restarted after unexpected shutdown (6.0.9.17/1/2)") == []
