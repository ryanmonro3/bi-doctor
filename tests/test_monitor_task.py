"""The monitor's scheduled task, its clean stop, and the install offer. No real tasks."""

import json
import subprocess
import threading
import time
import xml.etree.ElementTree as ET
from datetime import datetime
from pathlib import Path

import pytest

from bidoctor.cli import monitor_cmd
from bidoctor.cli.main import main
from bidoctor.core.paths import Paths
from bidoctor.monitor import task
from bidoctor.monitor.runtime import (
    STOP,
    Collector,
    Monitor,
    Reading,
    lock_held,
    read_heartbeat,
    request_stop,
)
from bidoctor.monitor.store import Store
from bidoctor.monitor.summary import Series

NS = {"t": "http://schemas.microsoft.com/windows/2004/02/mit/task"}


@pytest.fixture(autouse=True)
def isolated_home(tmp_path, monkeypatch):
    """Never the real data folder. Tests that would reach schtasks pass a fake runner."""
    monkeypatch.setenv("BIDOCTOR_HOME", str(tmp_path))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "user"))
    return tmp_path


class FakeSchtasks:
    """Records schtasks calls; answers /Query with ``installed``."""

    def __init__(self, installed=False, fail=()):
        self.installed = installed
        self.fail = set(fail)
        self.calls = []
        self.xml = None

    def __call__(self, cmd, **_kw):
        verb = cmd[1]
        self.calls.append(verb)
        if verb == "/Create":
            self.xml = Path(cmd[cmd.index("/XML") + 1]).read_text(encoding="utf-16")
        rc = 1 if verb in self.fail else 0
        if verb == "/Query":
            rc = 0 if self.installed else 1
        return subprocess.CompletedProcess(cmd, rc, "", "ERROR: denied" if rc else "")


def test_task_xml_has_the_agreed_settings():
    xml = task.task_xml(
        Path(r"C:\Program Files\bi & doctor\venv\Scripts\python.exe"),
        "-m bidoctor monitor run --task",
        Path(r"C:\ProgramData\bi-doctor\data"),
        datetime(2026, 11, 22, 14, 0, 0),
    )
    root = ET.fromstring(xml.replace('encoding="UTF-16"', ""))  # noqa: S314 - our own XML
    assert root.find("t:Principals/t:Principal/t:UserId", NS).text == "S-1-5-18"
    settings = root.find("t:Settings", NS)
    assert settings.find("t:Priority", NS).text == "7"
    assert settings.find("t:ExecutionTimeLimit", NS).text == "PT0S"
    assert settings.find("t:MultipleInstancesPolicy", NS).text == "IgnoreNew"
    assert settings.find("t:DisallowStartIfOnBatteries", NS).text == "false"
    assert root.find("t:Triggers/t:BootTrigger", NS) is not None
    rep = root.find("t:Triggers/t:TimeTrigger/t:Repetition/t:Interval", NS)
    assert rep.text == "PT5M"
    assert root.find("t:Triggers/t:TimeTrigger/t:StartBoundary", NS).text == "2026-11-22T14:00:00"
    cmd = root.find("t:Actions/t:Exec/t:Command", NS).text
    assert cmd == r"C:\Program Files\bi & doctor\venv\Scripts\python.exe"
    assert "&amp;" in xml  # escaped in the file


def test_task_arguments_are_isolated_and_ignore_the_environment(monkeypatch, tmp_path):
    monkeypatch.setattr(task, "install_root", lambda: None)
    default = Paths(Paths.default_root_ignoring_env())
    assert task.task_arguments(default) == "-I -m bidoctor monitor run --task"
    custom = tmp_path / "data root"
    assert task.task_arguments(Paths(custom)).endswith(f'--home "{custom}"')
    assert task.task_arguments(Paths(Path(str(custom) + "\\"))).endswith(f'--home "{custom}"')


def test_installed_copy_uses_its_own_python_home_and_folder(monkeypatch, tmp_path):
    root = tmp_path / "Program Files" / "bi-doctor"
    exe = root / "venv" / "Scripts" / "python.exe"
    exe.parent.mkdir(parents=True)
    exe.write_bytes(b"")
    (root / "install.json").write_text('{"data_dir": "D:\\\\bidata"}', encoding="utf-8")
    monkeypatch.setattr(task, "install_root", lambda: root)
    monkeypatch.setenv("BIDOCTOR_INSTALL", str(tmp_path / "elsewhere"))  # ignored
    monkeypatch.setenv("BIDOCTOR_HOME", str(tmp_path / "user-controlled"))  # ignored
    assert task.python_for_task() == exe
    assert task.task_workdir(Paths(tmp_path)) == root  # never the data folder
    assert task.task_home(Paths(tmp_path / "user-controlled")) == Path("D:\\bidata")
    assert task.task_arguments(Paths(tmp_path)).endswith('--home "D:\\bidata"')


def test_development_copy_is_not_an_install():
    assert task.install_root() is None  # this checkout runs from src, not from a venv
    assert task.python_for_task().name.startswith("python")


def test_install_creates_then_starts_and_removes_the_xml(tmp_path):
    fake = FakeSchtasks()
    task.install(Paths(tmp_path), runner=fake, start=datetime(2026, 11, 22, 14, 0))
    assert fake.calls == ["/Create", "/Run"]
    assert "<Priority>7</Priority>" in fake.xml
    assert not list((tmp_path / "data").glob("monitor-task-*.xml"))


def test_install_failure_is_reported(tmp_path):
    with pytest.raises(task.TaskError, match="denied"):
        task.install(Paths(tmp_path), runner=FakeSchtasks(fail={"/Create"}))
    assert not list((tmp_path / "data").glob("*.xml"))


def test_uninstall_stops_cleanly_then_deletes(tmp_path):
    fake = FakeSchtasks(installed=True)
    stopped = []
    assert task.uninstall(Paths(tmp_path), runner=fake, stop=lambda d: stopped.append(d) or True)
    assert fake.calls == ["/Query", "/Change", "/Delete"]
    assert stopped == [tmp_path / "data"]


def test_uninstall_ends_the_task_when_the_monitor_does_not_stop(tmp_path):
    fake = FakeSchtasks(installed=True)
    assert task.uninstall(Paths(tmp_path), runner=fake, stop=lambda d: False)
    assert fake.calls == ["/Query", "/Change", "/End", "/Delete"]


def test_uninstall_without_a_task(tmp_path):
    fake = FakeSchtasks(installed=False)
    assert task.uninstall(Paths(tmp_path), runner=fake, stop=lambda d: True) is False
    assert fake.calls == ["/Query"]


def test_is_installed_when_schtasks_is_missing():
    def missing(*_a, **_k):
        raise FileNotFoundError("schtasks.exe")

    assert task.is_installed(missing) is None


# --- clean stop ----------------------------------------------------------------


class Tick(Collector):
    name = "tick"
    interval = 0.2

    def collect(self, now):
        return [Reading(Series("tick", "x", "v"), now, 1.0)]


def _monitor(data):
    return Monitor(
        data,
        [Tick()],
        store_factory=lambda p: Store(p, free_bytes=lambda: 10 << 30),
        flush_every=0.5,
    )


def test_lock_held_and_request_stop_timeout(tmp_path):
    assert not lock_held(tmp_path)
    assert request_stop(tmp_path, timeout=0.1) is True  # nothing running
    m = _monitor(tmp_path)
    assert m.acquire_lock()
    try:
        assert lock_held(tmp_path)
        assert request_stop(tmp_path, timeout=0.3, sleep=lambda _s: None) is False
        assert (tmp_path / STOP).exists()
    finally:
        m.release_lock()
    assert not lock_held(tmp_path)


def test_stop_file_stops_a_running_monitor(tmp_path):
    (tmp_path / STOP).write_text("old request")  # left over: must not stop the new run
    m = _monitor(tmp_path)
    runner = threading.Thread(target=m.run, kwargs={"seconds": 60})
    runner.start()
    deadline = time.time() + 20
    while time.time() < deadline and not (tmp_path / "monitor.heartbeat.json").exists():
        time.sleep(0.1)
    assert runner.is_alive()
    t0 = time.time()
    assert request_stop(tmp_path, timeout=30)
    runner.join(timeout=30)
    assert not runner.is_alive() and time.time() - t0 < 25
    hb = read_heartbeat(tmp_path)
    assert hb["stopped"] and hb["account"]
    assert not (tmp_path / STOP).exists()


# --- CLI -----------------------------------------------------------------------


def test_run_from_the_task_exits_quietly_when_already_running(isolated_home, monkeypatch):
    data = isolated_home / "data"
    m = _monitor(data)
    assert m.acquire_lock()
    try:
        assert main(["monitor", "run", "--task"]) == 0
    finally:
        m.release_lock()


def test_status_shows_the_task(capsys, isolated_home, monkeypatch):
    monkeypatch.setattr(task, "is_installed", lambda: True)
    data = isolated_home / "data"
    data.mkdir()
    now = time.time()
    beat = {"pid": 7, "account": "SYSTEM", "started": now - 60, "updated": now,
            "stopped": None, "collectors": {}}  # fmt: skip
    (data / "monitor.heartbeat.json").write_text(json.dumps(beat))
    assert main(["monitor", "status"]) == 0
    out = capsys.readouterr().out
    assert "Scheduled task: installed" in out and "Account SYSTEM" in out
    monkeypatch.setattr(task, "is_installed", lambda: False)
    main(["monitor", "status"])
    assert "not installed" in capsys.readouterr().out


def test_offer_install_defaults_to_no(isolated_home, monkeypatch):
    calls = []
    monkeypatch.setattr(task, "install", lambda paths: calls.append(paths))
    said = []
    assert not monitor_cmd.offer_install(Paths(isolated_home), lambda _q: "", said.append)
    assert calls == []
    assert any("SYSTEM" in s for s in said) and any("not installed" in s for s in said)


def test_offer_install_yes_installs_and_waits_for_the_heartbeat(isolated_home, monkeypatch):
    data = isolated_home / "data"

    def fake_install(paths):
        data.mkdir(parents=True, exist_ok=True)
        beat = {"started": time.time() + 1, "account": "SYSTEM"}
        (data / "monitor.heartbeat.json").write_text(json.dumps(beat))

    monkeypatch.setattr(task, "install", fake_install)
    said = []
    assert monitor_cmd.offer_install(Paths(isolated_home), lambda _q: "y", said.append)
    assert "The monitor is running as SYSTEM." in said


def test_setup_offers_the_monitor_only_when_it_is_missing(capsys, monkeypatch):
    from bidoctor.cli import main as main_mod

    offered = []
    monkeypatch.setattr(monitor_cmd, "offer_install", lambda *a, **k: offered.append(1))
    monkeypatch.setattr(task, "is_admin", lambda: True)
    monkeypatch.setattr(task, "is_installed", lambda: True)
    assert main_mod._offer_monitor() == 0 and offered == []
    monkeypatch.setattr(task, "is_installed", lambda: False)
    assert main_mod._offer_monitor() == 0 and offered == [1]
    monkeypatch.setattr(task, "is_admin", lambda: False)
    assert main_mod._offer_monitor() == 0 and offered == [1]
