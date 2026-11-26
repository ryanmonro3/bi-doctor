"""The monitor's Windows scheduled task: install, remove, query.

The task runs ``python -m bidoctor monitor run --task`` as SYSTEM at below-normal
priority. It starts at boot and is triggered again every 5 minutes; a second copy
exits at once (the monitor's lock file), so the effect is "restart it if it stopped".
The task is created with ``schtasks.exe`` from an XML definition, which is the only
way to set every one of these options without PowerShell.
"""

from __future__ import annotations

import contextlib
import json
import os
import subprocess
import sys
import tempfile
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from xml.sax.saxutils import escape

from bidoctor.core.paths import Paths
from bidoctor.monitor.runtime import request_stop

TASK = r"\bi-doctor\Monitor"
REPEAT_MINUTES = 5
BOOT_DELAY = "PT1M"  # give Blue Iris a minute to start first
PRIORITY = 7  # Task Scheduler priority 7 = below normal

Runner = Callable[..., subprocess.CompletedProcess]


class TaskError(Exception):
    pass


def schtasks() -> str:
    root = os.environ.get("SYSTEMROOT") or r"C:\Windows"
    return str(Path(root) / "System32" / "schtasks.exe")


def install_root() -> Path | None:
    """The install folder (C:\\Program Files\\bi-doctor), found from where this package is
    installed (venv\\Lib\\site-packages\\bidoctor), never from environment variables: the
    task runs as SYSTEM, and a user can set their own environment."""
    import bidoctor

    pkg = Path(bidoctor.__file__).resolve().parent
    venv = pkg.parents[2] if len(pkg.parents) > 2 else None
    if venv is None or venv.name.lower() != "venv":
        return None
    if not (venv / "Scripts" / "python.exe").exists():
        return None
    return venv.parent


def python_for_task() -> Path:
    """The installed bi-doctor's Python, else this one (development)."""
    root = install_root()
    return root / "venv" / "Scripts" / "python.exe" if root else Path(sys.executable)


def task_home(paths: Paths) -> Path:
    """The data folder the task uses: the installer's choice (install.json, next to the
    program, admin-only), else the folder this command uses."""
    root = install_root()
    if root:
        try:
            info = json.loads((root / "install.json").read_text(encoding="utf-8-sig"))
            if isinstance(info, dict) and info.get("data_dir"):
                return Path(str(info["data_dir"]))
        except (OSError, ValueError):
            pass
    return paths.root


def task_arguments(paths: Paths) -> str:
    # -I: isolated mode. Without it, "python -m" imports from the working folder first.
    args = "-I -m bidoctor monitor run --task"
    home = task_home(paths)
    if home.resolve() != Paths.default_root_ignoring_env().resolve():
        args += f' --home "{str(home).rstrip(chr(92))}"'  # a trailing \ would escape the quote
    return args


def task_workdir(paths: Paths) -> Path:
    return install_root() or paths.data


def task_xml(command: Path, arguments: str, workdir: Path, start: datetime) -> str:
    """The task definition. ``start`` anchors the 5-minute repetition."""
    return f"""<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.4" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo>
    <Author>bi-doctor</Author>
    <Description>bi-doctor monitor: records Blue Iris, camera and network health. \
Read-only; it changes no settings. Remove with "bidoctor monitor uninstall".</Description>
  </RegistrationInfo>
  <Triggers>
    <BootTrigger>
      <Enabled>true</Enabled>
      <Delay>{BOOT_DELAY}</Delay>
    </BootTrigger>
    <TimeTrigger>
      <StartBoundary>{start:%Y-%m-%dT%H:%M:%S}</StartBoundary>
      <Enabled>true</Enabled>
      <Repetition>
        <Interval>PT{REPEAT_MINUTES}M</Interval>
        <StopAtDurationEnd>false</StopAtDurationEnd>
      </Repetition>
    </TimeTrigger>
  </Triggers>
  <Principals>
    <Principal id="Author">
      <UserId>S-1-5-18</UserId>
      <RunLevel>HighestAvailable</RunLevel>
    </Principal>
  </Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <AllowHardTerminate>true</AllowHardTerminate>
    <StartWhenAvailable>true</StartWhenAvailable>
    <RunOnlyIfNetworkAvailable>false</RunOnlyIfNetworkAvailable>
    <IdleSettings>
      <StopOnIdleEnd>false</StopOnIdleEnd>
      <RestartOnIdle>false</RestartOnIdle>
    </IdleSettings>
    <AllowStartOnDemand>true</AllowStartOnDemand>
    <Enabled>true</Enabled>
    <Hidden>false</Hidden>
    <RunOnlyIfIdle>false</RunOnlyIfIdle>
    <WakeToRun>false</WakeToRun>
    <ExecutionTimeLimit>PT0S</ExecutionTimeLimit>
    <Priority>{PRIORITY}</Priority>
  </Settings>
  <Actions Context="Author">
    <Exec>
      <Command>{escape(str(command))}</Command>
      <Arguments>{escape(arguments)}</Arguments>
      <WorkingDirectory>{escape(str(workdir))}</WorkingDirectory>
    </Exec>
  </Actions>
</Task>
"""


def _run(runner: Runner, *args: str) -> subprocess.CompletedProcess:
    try:
        return runner(
            [schtasks(), *args],
            capture_output=True,
            text=True,
            errors="replace",
            stdin=subprocess.DEVNULL,
            timeout=60,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise TaskError(f"schtasks failed: {exc}") from exc


def _message(p: subprocess.CompletedProcess) -> str:
    return (p.stderr or p.stdout or "").strip() or f"exit code {p.returncode}"


def is_installed(runner: Runner = subprocess.run) -> bool | None:
    """True or False; None if Task Scheduler cannot be asked (not Windows)."""
    try:
        p = _run(runner, "/Query", "/TN", TASK)
    except TaskError:
        return None
    return p.returncode == 0


def install(paths: Paths, runner: Runner = subprocess.run, start: datetime | None = None) -> None:
    """Create (or replace) the task and start it now."""
    paths.data.mkdir(parents=True, exist_ok=True)
    xml = task_xml(
        python_for_task(), task_arguments(paths), task_workdir(paths), start or datetime.now()
    )
    fd, name = tempfile.mkstemp(prefix="monitor-task-", suffix=".xml", dir=paths.data)
    os.close(fd)
    try:
        Path(name).write_text(xml, encoding="utf-16")
        p = _run(runner, "/Create", "/TN", TASK, "/XML", name, "/F")
        if p.returncode != 0:
            raise TaskError(f"Creating the scheduled task failed: {_message(p)}")
    finally:
        Path(name).unlink(missing_ok=True)
    p = _run(runner, "/Run", "/TN", TASK)
    if p.returncode != 0:
        raise TaskError(f"The task was created but did not start: {_message(p)}")


def uninstall(
    paths: Paths,
    runner: Runner = subprocess.run,
    stop: Callable[[Path], bool] = request_stop,
) -> bool:
    """Stop the monitor cleanly, then remove the task. False if there was no task."""
    if not is_installed(runner):
        stop(paths.data)  # a monitor started by hand is stopped too
        return False
    _run(runner, "/Change", "/TN", TASK, "/DISABLE")  # no restart while it stops
    if not stop(paths.data):
        _run(runner, "/End", "/TN", TASK)
        _end_monitor_process(paths, runner)
    p = _run(runner, "/Delete", "/TN", TASK, "/F")
    if p.returncode != 0:
        raise TaskError(f"Removing the scheduled task failed: {_message(p)}")
    return True


def _end_monitor_process(paths: Paths, runner: Runner) -> None:
    """Last resort when the monitor did not stop: end the process named in its heartbeat.

    The venv's python.exe starts the real interpreter as a child, so ending the task
    alone may leave the monitor running. Only done while the monitor's lock is held,
    which shows that process is still the monitor.
    """
    from bidoctor.monitor.runtime import lock_held, read_heartbeat

    hb = read_heartbeat(paths.data) or {}
    pid = hb.get("pid")
    if not isinstance(pid, int) or pid <= 0 or not lock_held(paths.data):
        return
    root = os.environ.get("SYSTEMROOT") or r"C:\Windows"
    with contextlib.suppress(OSError, subprocess.TimeoutExpired):
        runner(
            [str(Path(root) / "System32" / "taskkill.exe"), "/PID", str(pid), "/F"],
            capture_output=True,
            text=True,
            stdin=subprocess.DEVNULL,
            timeout=30,
        )


def consent_text(paths: Paths, retention_days: int) -> list[str]:
    return [
        "The monitor runs in the background as a Windows scheduled task:",
        "  - as SYSTEM, so it works with nobody logged in, at below-normal priority",
        f"  - starts with Windows, and is restarted within {REPEAT_MINUTES} minutes if it stops",
        "  - only reads Blue Iris, Windows and network data; it changes no settings",
        f"  - stores about 5 MB a day in {paths.data}, keeping {retention_days} days",
        "  - remove it with 'bidoctor monitor uninstall' or the bi-doctor uninstaller",
    ]


def is_admin() -> bool:
    try:
        import ctypes

        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except (AttributeError, OSError):
        return False
