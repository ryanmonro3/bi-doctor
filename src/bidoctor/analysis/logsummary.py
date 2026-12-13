"""Summarise Blue Iris log entries into the facts the rules need.

Standard library only, so the scan works without any extra packages.
Times stay as they appear in the log (local time, naive datetimes).
"""

from __future__ import annotations

import ipaddress
import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime

from bidoctor.discovery.bilog import LogEntry

# Line formats below are documented in docs/design/research-0.2.md.
_AI_MS = re.compile(r"(\d+)\s*ms\s*$")
_ADDR = re.compile(r"^\[([0-9A-Fa-f:.]*)\]:")
# message prefix -> issue kind. Checked in order; the first match wins.
DECODER_ISSUES = (
    ("HW decode could not start", "hw_decode_failed"),
    ("Abandoning deadlocked decoder thread", "decoder_deadlock"),
    ("Clip: Cannot append", "clip_corrupt"),
    ("Clip: write error", "clip_write_error"),
    ("Clip: Unsupported hardware compression", "clip_unsupported_hw"),
)  # "Signal: Out of memory" is handled with the other Signal lines
DB_ISSUES = (
    ("AddToBIDB failed", "add_failed"),
    ("live.sem stuck", "live_sem_stuck"),
    ("DBRegenerate: could not obtain exclusive DB access", "no_exclusive_access"),
)
_VERSION_AVAILABLE = re.compile(r"Version (\d+(?:\.\d+){2,3}) is now available")
_RESTART_VERSION = re.compile(r"Restarted after unexpected shutdown \((\d+(?:\.\d+){2,3})")
_STARTED_VERSION = re.compile(r"Started version (\d+(?:\.\d+){2,3})")
# Starts of camera lines that every Blue Iris 6 log has in some mix (signal, motion and
# AI triggers, clip housekeeping, notifications). If a log's camera lines almost never
# start like this, its format is not one bi-doctor knows, and finding no stream losses
# in it proves nothing (see rules/coverage.py).
KNOWN_CAMERA_LINES = ("Signal:", "Trigger:", "AI:", "DeleteFile", "Push:", "Email:",
                      "Retaining", "AddToBIDB")  # fmt: skip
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
    restores: list[datetime] = field(default_factory=list)  # "Signal: restored" times

    @property
    def events(self) -> int:
        return len(self.losses) + self.retries + self.socket_errors + self.timeouts


@dataclass(frozen=True, slots=True)
class AiCheck:
    time: datetime
    ms: int
    found: bool  # False for "Alert canceled [nothing found]"


@dataclass(frozen=True, slots=True)
class LogIssue:
    time: datetime
    obj: str  # camera short name, or "App", "AI", "DB"
    kind: str


@dataclass(frozen=True, slots=True)
class Login:
    time: datetime
    ok: bool
    where: str  # "this PC", "local network", "outside" or "unknown"


def classify_address(text: str) -> str:
    """Where a web client was, from Blue Iris's bracketed address. Never stored."""
    try:
        ip = ipaddress.ip_address(text)
    except ValueError:
        return "unknown"
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    if ip.is_unspecified:
        return "unknown"
    if ip.is_loopback:
        return "this PC"
    if ip.is_private or ip.is_link_local:
        return "local network"
    return "outside"


@dataclass(frozen=True, slots=True)
class Ban:
    """Blue Iris banned a web client ("Banning [address]: reason")."""

    time: datetime
    where: str  # "this PC", "local network", "outside" or "unknown"
    reason: str  # one of a few known reasons (_ban_reason); never Blue Iris's own text


_BAN = re.compile(r"^Banning\s+\[?([0-9A-Fa-f.:]+)\]?\s*:?\s*(.*)$")
# Ban reasons kept (from users' reports); anything else is "another reason", so that
# nothing Blue Iris adds to the line (a user name, a URL) is kept.
_BAN_REASONS = (
    ("bad url", "bad URL match"),
    ("invalid protocol", "invalid protocol"),
    ("login", "failed logins"),
    ("auth", "failed logins"),
    ("password", "failed logins"),
)


def _ban_reason(text: str) -> str:
    low = text.lower()
    if not low.strip(" ."):
        return "no reason given"
    return next((label for word, label in _BAN_REASONS if word in low), "another reason")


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
    # First time each Blue Iris version was seen starting (local time, as in the log).
    version_first_started: dict[str, datetime] = field(default_factory=dict)
    update_available: str | None = None
    update_seen: datetime | None = None
    security_notice: datetime | None = None
    folders: dict[str, FolderUsage] = field(default_factory=dict)
    entries: int = 0
    starts: list[datetime] = field(default_factory=list)  # Blue Iris started or restarted
    ai_checks: dict[str, list[AiCheck]] = field(default_factory=dict)  # per camera log name
    ai_errors: list[LogIssue] = field(default_factory=list)
    decoder_issues: list[LogIssue] = field(default_factory=list)
    db_issues: list[LogIssue] = field(default_factory=list)
    logins: list[Login] = field(default_factory=list)
    bans: list[Ban] = field(default_factory=list)
    # The built-in AI losing its graphics processor: gpu_lost, cpu_fallback (it now runs
    # on the processor) or other_adapter (another graphics processor); obj: the GPU name.
    ai_gpu: list[LogIssue] = field(default_factory=list)
    # A separate AI server coming online: (time, name), e.g. "CodeProject.AI".
    ai_servers: list[tuple[datetime, str]] = field(default_factory=list)
    # Nightly database compaction: (start, seconds), seconds None when it never finished.
    compactions: list[tuple[datetime, float | None]] = field(default_factory=list)
    # Lines per log object (camera short name, App, AI...), and how many of them start
    # like a known camera line (KNOWN_CAMERA_LINES).
    lines_by_object: dict[str, int] = field(default_factory=dict)
    known_by_object: dict[str, int] = field(default_factory=dict)

    @property
    def days(self) -> float:
        if not self.first or not self.last:
            return 0.0
        return max((self.last - self.first).total_seconds() / 86400, 1 / 24)

    def per_day(self, n: int) -> float:
        return n / self.days if self.days else 0.0


def summarize(entries: Iterable[LogEntry]) -> LogSummary:
    s = LogSummary()
    ai_seen: set[tuple[str, datetime]] = set()
    for e in entries:
        s.entries += 1
        if s.first is None or e.time < s.first:
            s.first = e.time
        if s.last is None or e.time > s.last:
            s.last = e.time
        msg = e.message
        s.lines_by_object[e.obj] = s.lines_by_object.get(e.obj, 0) + 1
        if msg.startswith(KNOWN_CAMERA_LINES):
            s.known_by_object[e.obj] = s.known_by_object.get(e.obj, 0) + 1
        if msg.startswith("Signal:"):
            cam = s.signal.setdefault(e.obj, CameraSignal(e.obj))
            low = msg.lower()
            if "stream loss" in low or "no signal" in low:
                cam.losses.append(e.time)
            elif "restored" in low:
                cam.restored += 1
                cam.restores.append(e.time)
            elif "retry" in low:
                cam.retries += 1
            elif "socket" in low:
                cam.socket_errors += 1
            elif "timeout" in low or "12002" in low:
                cam.timeouts += 1
            elif "out of memory" in low:
                s.decoder_issues.append(LogIssue(e.time, e.obj, "out_of_memory"))
        elif msg.startswith(("AI:", "Trigger: Alert canceled")):
            _ai_line(s, ai_seen, e)
        elif e.obj == "AI" and (m := _AI_SERVER_ONLINE.match(msg)):
            s.ai_servers.append((e.time, m.group(1)))
        elif e.obj == "AI" and (kind := _gpu_kind(msg)) is not None:
            s.ai_gpu.append(LogIssue(e.time, _gpu_name(msg), kind))
        elif e.obj == "DB" and msg.startswith("DBCompact: started"):
            s.compactions.append((e.time, None))
        elif e.obj == "DB" and msg.startswith("DBCompact: OK") and s.compactions:
            start, done = s.compactions[-1]
            if done is None and (e.time - start).total_seconds() < 86400:
                s.compactions[-1] = (start, max(0.0, (e.time - start).total_seconds()))
        elif e.obj == "AI" and "fail" in msg.lower():
            kind = "model_failed" if msg.startswith(("Init", "KnownFaces")) else "detection_failed"
            s.ai_errors.append(LogIssue(e.time, e.obj, kind))
        elif msg.startswith("Restarted after unexpected shutdown"):
            s.restarts.append(e.time)
            s.starts.append(e.time)
            m = _RESTART_VERSION.search(msg)
            if m:
                s.versions_seen.add(m.group(1))
                _first_start(s, m.group(1), e.time)
        elif msg.startswith("Started version"):
            s.starts.append(e.time)
            m = _STARTED_VERSION.search(msg)
            if m:
                s.versions_seen.add(m.group(1))
                _first_start(s, m.group(1), e.time)
        elif msg.startswith("Banning"):
            m = _BAN.match(msg)
            if m:
                s.bans.append(Ban(e.time, classify_address(m.group(1)), _ban_reason(m.group(2))))
        elif msg.startswith("[") and ("]: Login" in msg or "]: AuthFailed" in msg):
            m = _ADDR.match(msg)
            where = classify_address(m.group(1)) if m else "unknown"
            s.logins.append(Login(e.time, "AuthFailed" not in msg, where))
        elif (kind := _issue(msg, DECODER_ISSUES)) is not None:
            s.decoder_issues.append(LogIssue(e.time, e.obj, kind))
        elif (kind := _issue(msg, DB_ISSUES)) is not None:
            s.db_issues.append(LogIssue(e.time, e.obj, kind))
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


# "CodeProject.AI: is online" (the test PC, July 2026, when it used CodeProject.AI).
_AI_SERVER_ONLINE = re.compile(r"^([A-Za-z][\w .-]{1,40}?): is online")

_GPU_NAME = re.compile(
    r"(?:using DirectML: |GPU lost during analysis: |DirectML: )"
    r"(.{3,60}?)(?: - | unavailable|,|$)"
)


def _gpu_kind(msg: str) -> str | None:
    """The AI's lines about its graphics processor (seen on Blue Iris 6.1, Nov 2026)."""
    if msg.startswith("GPU lost during analysis") or "GPU lost (" in msg:
        return "gpu_lost"
    if "unavailable, using CPU" in msg:
        return "cpu_fallback"
    if "unavailable, using DirectML" in msg:
        return "other_adapter"
    return None


def _gpu_name(msg: str) -> str:
    m = _GPU_NAME.search(msg)
    return m.group(1).strip() if m else ""


def _issue(msg: str, table: tuple[tuple[str, str], ...]) -> str | None:
    for prefix, kind in table:
        if msg.startswith(prefix):
            return kind
    return None


def _ai_line(s: LogSummary, seen: set[tuple[str, datetime]], e: LogEntry) -> None:
    """One AI check per camera and timestamp: its Faces and Objects lines share both."""
    msg = e.message
    if msg.startswith(("AI: error", "AI: not responding")):
        kind = "not_responding" if "not responding" in msg else "error"
        s.ai_errors.append(LogIssue(e.time, e.obj, kind))
        return
    m = _AI_MS.search(msg[-40:])  # the time is at the end; never scan a long line
    if not m or (e.obj, e.time) in seen:
        return
    seen.add((e.obj, e.time))
    found = msg.startswith("AI:")
    s.ai_checks.setdefault(e.obj, []).append(AiCheck(e.time, int(m.group(1)), found))


def version_tuple(v: str | None) -> tuple[int, ...]:
    if not v:
        return ()
    try:
        return tuple(int(x) for x in v.split("."))
    except ValueError:
        return ()


def _first_start(s: LogSummary, version: str, when: datetime) -> None:
    old = s.version_first_started.get(version)
    if old is None or when < old:
        s.version_first_started[version] = when
