"""A scan started from the app: ``bidoctor scan`` run as its own process (the same
command the Start menu shortcut runs, so the results are the same), with no window, its
output kept line by line for the page. One at a time."""

from __future__ import annotations

import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

MAX_LINES = 2000
MAX_LINE = 500
SECONDS_RANGE = (10, 300)  # network test length the page may ask for
REPORT_PREFIX = "Full report: "


def python_for_child() -> str:
    """The console Python next to this one: the app runs under pythonw, which has no
    output to read (the child gets no window: CREATE_NO_WINDOW)."""
    exe = Path(sys.executable)
    console = exe.with_name("python.exe")
    return str(console if console.exists() else exe)


def scan_command(home: Path, seconds: int | None) -> list[str]:
    cmd = [python_for_child(), "-I", "-X", "utf8", "-m", "bidoctor", "--home", str(home), "scan"]
    cmd += ["--no-network"] if seconds == 0 else (["--seconds", str(seconds)] if seconds else [])
    return cmd


class ScanJob:
    def __init__(self, cmd: list[str], reports: Path) -> None:
        self.cmd = cmd
        self.reports = reports
        self.lines: list[str] = []
        self.started = time.time()
        self.finished: float | None = None
        self.code: int | None = None
        self.report: str | None = None  # path under the reports folder, as the app opens it
        self.stopped = False
        self._proc: subprocess.Popen[str] | None = None
        self._lock = threading.Lock()

    @property
    def running(self) -> bool:
        return self.finished is None

    def start(self) -> None:
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self) -> None:
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        try:
            self._proc = subprocess.Popen(  # noqa: S603 - bi-doctor's own command
                self.cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                stdin=subprocess.DEVNULL, text=True, encoding="utf-8", errors="replace",
                creationflags=flags,
            )  # fmt: skip
            with self._lock:
                if self.stopped:  # Stop was pressed while it started
                    self._proc.terminate()
            for raw in self._proc.stdout or ():
                self._add(raw.rstrip("\r\n"))
            self.code = self._proc.wait()
        except OSError as exc:
            self._add(f"The scan could not be started: {exc}")
            self.code = -1
        except Exception as exc:  # noqa: BLE001 - never leave the job "running"
            with self._lock:  # not through _add, which may be what failed
                self.lines.append(f"The scan failed: {type(exc).__name__}: {exc}"[:MAX_LINE])
            if self._proc is not None and self._proc.poll() is None:
                self._proc.terminate()
            self.code = -1
        finally:
            self.finished = time.time()

    def _add(self, line: str) -> None:
        line = line[:MAX_LINE]
        if line.startswith(REPORT_PREFIX):
            self.report = self._relative(line[len(REPORT_PREFIX) :].strip())
        with self._lock:
            if len(self.lines) < MAX_LINES:
                self.lines.append(line)

    def _relative(self, path: str) -> str | None:
        try:
            rel = Path(path).resolve().relative_to(self.reports.resolve())
        except (OSError, ValueError):
            return None
        return rel.as_posix()

    def stop(self) -> bool:
        """Stop the scan; asked for before the process has started, it stops at once."""
        if not self.running:
            return False
        with self._lock:
            self.stopped = True
            proc = self._proc
        if proc is not None:
            proc.terminate()
        return True

    def state(self) -> dict[str, Any]:
        with self._lock:
            lines = list(self.lines)
        return {
            "running": self.running, "started": int(self.started),
            "finished": int(self.finished) if self.finished else None, "code": self.code,
            "stopped": self.stopped, "report": self.report, "lines": lines,
        }  # fmt: skip
