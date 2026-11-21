"""Summarise Blue Iris log entries into the facts the rules need.

Standard library only, so the scan works without any extra packages.
Times stay as they appear in the log (local time, naive datetimes).
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime

from bidoctor.discovery.bilog import LogEntry

_VERSION_AVAILABLE = re.compile(r"Version (\d+(?:\.\d+){2,3}) is now available")
_RESTART_VERSION = re.compile(r"Restarted after unexpected shutdown \((\d+(?:\.\d+){2,3})")
_DELETE = re.compile(
    r"Delete:.*?\[?(?P<used>[\d.]+)/(?P<cap>[\d.]+)GB,\s*(?P<free>[\d.]+)GB free", re.I
)
_DELETE_HOURS = re.compile(r"\[(?P<hours>\d+)/(?P<cap>\d+) hrs")


@dataclass
class CameraSignal:
    short_name: str
    losses: list[datetime] = field(default_factory=list)
    retries: int = 0
    restored: int = 0
    socket_errors: int = 0
    timeouts: int = 0

    @property
    def events(self) -> int:
        return len(self.losses) + self.retries + self.socket_errors + self.timeouts


@dataclass
class FolderUsage:
    name: str
    used_gb: float
    cap_gb: float
    free_gb: float
    when: datetime
    hours: int | None = None
    hours_cap: int | None = None


@dataclass
class LogSummary:
    first: datetime | None = None
    last: datetime | None = None
    signal: dict[str, CameraSignal] = field(default_factory=dict)
    restarts: list[datetime] = field(default_factory=list)
    versions_seen: set[str] = field(default_factory=set)
    update_available: str | None = None
    update_seen: datetime | None = None
    security_notice: datetime | None = None
    folders: dict[str, FolderUsage] = field(default_factory=dict)
    entries: int = 0

    @property
    def days(self) -> float:
        if not self.first or not self.last:
            return 0.0
        return max((self.last - self.first).total_seconds() / 86400, 1 / 24)

    def per_day(self, n: int) -> float:
        return n / self.days if self.days else 0.0


def summarize(entries: Iterable[LogEntry]) -> LogSummary:
    s = LogSummary()
    for e in entries:
        s.entries += 1
        if s.first is None or e.time < s.first:
            s.first = e.time
        if s.last is None or e.time > s.last:
            s.last = e.time
        msg = e.message
        if msg.startswith("Signal:"):
            cam = s.signal.setdefault(e.obj, CameraSignal(e.obj))
            low = msg.lower()
            if "stream loss" in low or "no signal" in low:
                cam.losses.append(e.time)
            elif "restored" in low:
                cam.restored += 1
            elif "retry" in low:
                cam.retries += 1
            elif "socket" in low:
                cam.socket_errors += 1
            elif "timeout" in low or "12002" in low:
                cam.timeouts += 1
        elif msg.startswith("Restarted after unexpected shutdown"):
            s.restarts.append(e.time)
            m = _RESTART_VERSION.search(msg)
            if m:
                s.versions_seen.add(m.group(1))
        elif "is now available" in msg:
            m = _VERSION_AVAILABLE.search(msg)
            if m and (s.update_seen is None or e.time >= s.update_seen):
                s.update_available, s.update_seen = m.group(1), e.time
        elif "Critical Security Update" in msg:
            s.security_notice = e.time
        elif msg.startswith("Delete:"):
            m = _DELETE.search(msg)
            if m:
                h = _DELETE_HOURS.search(msg)
                s.folders[e.obj] = FolderUsage(
                    name=e.obj,
                    used_gb=float(m.group("used")),
                    cap_gb=float(m.group("cap")),
                    free_gb=float(m.group("free")),
                    when=e.time,
                    hours=int(h.group("hours")) if h else None,
                    hours_cap=int(h.group("cap")) if h else None,
                )
    return s


def version_tuple(v: str | None) -> tuple[int, ...]:
    if not v:
        return ()
    try:
        return tuple(int(x) for x in v.split("."))
    except ValueError:
        return ()
