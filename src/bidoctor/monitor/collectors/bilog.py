"""Follows the Blue Iris log and turns its lines into events.

Line formats: docs/design/research-0.2.md. On first start the collector begins at
the end of the current file (the scan covers the history); after that it resumes
from the position saved in the heartbeat, and moves on to the next month's file
when Blue Iris starts one. Only complete lines are read.
"""

from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path
from typing import Any

from bidoctor.analysis.logsummary import DB_ISSUES, DECODER_ISSUES, classify_address
from bidoctor.discovery import bilog
from bidoctor.discovery.bilog import LogEntry
from bidoctor.monitor.runtime import Collector, Reading, Record
from bidoctor.monitor.store import Event
from bidoctor.monitor.summary import Series

MAX_READ = 5 << 20  # bytes per collect, so a huge backlog is read in steps
_AI_MS = re.compile(r"(\d+)\s*ms\s*$")
_ADDR = re.compile(r"^\[([0-9A-Fa-f:.]*)\]:")
_VERSION = re.compile(r"(\d+(?:\.\d+){2,3})")


def _issue(msg: str, table) -> str | None:
    for prefix, kind in table:
        if msg.startswith(prefix):
            return kind
    return None


def classify(e: LogEntry, cameras) -> list[tuple[str, dict[str, Any]] | tuple[str, None]]:
    """What a log line means for the monitor: a list of (kind, data).

    The kind "retry" is a per-minute count; "ai_ms" carries a time for a reading;
    everything else becomes an event. Lines that matter to nothing give [].
    """
    msg, obj = e.message, e.obj.strip()
    is_cam = obj.lower() in cameras
    if msg.startswith("Signal:"):
        low = msg.lower()
        if "stream loss" in low or "no signal" in low:
            return [("stream_loss", {"line": msg[:80]})]
        if "restored" in low:
            return [("reconnected", {})]
        if "retry" in low:
            return [("retry", None)]
        if "failed to connect" in low or "socket" in low or "timeout" in low:
            return [("connect_failed", {"line": msg[:80]})]
        if "out of memory" in low:
            return [("decoder_issue", {"kind": "out_of_memory"})]
        return []
    if msg.startswith(("AI: error", "AI: not responding")):
        return [("ai_error", {"kind": "not_responding" if "not responding" in msg else "error"})]
    if msg.startswith(("AI:", "Trigger: Alert canceled")) and is_cam:
        m = _AI_MS.search(msg[-40:])  # the time is at the end; never scan a long line
        if m:
            return [("ai_check", {"ms": int(m.group(1)), "found": msg.startswith("AI:")})]
        return []
    if obj == "AI" and "fail" in msg.lower():
        kind = "model_failed" if msg.startswith(("Init", "KnownFaces")) else "detection_failed"
        return [("ai_error", {"kind": kind})]
    if obj == "App":
        if msg.startswith("Restarted after unexpected shutdown"):
            v = _VERSION.search(msg)
            return [("bi_restarted_after_crash", {"version": v.group(1) if v else None})]
        if msg.startswith("Started version"):
            v = _VERSION.search(msg)
            return [("bi_started", {"version": v.group(1) if v else None})]
        if msg == "Stopped":
            return [("bi_stopped", {})]
    if msg.startswith("[") and ("]: Login" in msg or "]: AuthFailed" in msg):
        m = _ADDR.match(msg)  # the address itself is never kept
        return [
            (
                "login",
                {
                    "ok": "AuthFailed" not in msg,
                    "where": classify_address(m.group(1)) if m else "unknown",
                },
            )
        ]
    if (kind := _issue(msg, DECODER_ISSUES)) is not None:
        return [("decoder_issue", {"kind": kind})]
    if (kind := _issue(msg, DB_ISSUES)) is not None:
        return [("db_issue", {"kind": kind})]
    if msg.startswith("Delete: over quota"):
        return [("folder_over_quota", {})]
    return []


def _encoding(head: bytes) -> tuple[str, int]:
    """The file's encoding and the length of its byte-order mark."""
    if head.startswith(b"\xff\xfe"):
        return "utf-16-le", 2
    if head.startswith(b"\xfe\xff"):
        return "utf-16-be", 2
    if head.startswith(b"\xef\xbb\xbf"):
        return "utf-8", 3
    try:
        head.decode("utf-8")
    except UnicodeDecodeError as exc:
        if exc.start < len(head) - 4:  # not just a character cut at the end of the sample
            return "cp1252", 0
    return "utf-8", 0


class BilogCollector(Collector):
    name = "bilog"
    interval = 10.0

    def __init__(self, log_pattern: str | None, cameras: set[str] | dict[str, str]) -> None:
        """``cameras``: short names, or {name as it may appear in the log: short name}."""
        self.pattern = log_pattern
        pairs = cameras.items() if isinstance(cameras, dict) else ((c, c) for c in cameras)
        self.cameras = {k.lower(): v.lower() for k, v in pairs}
        self.file: str | None = None
        self.offset = 0
        self.fmt: str | None = None
        self.encoding = "utf-8"
        self._ai_seen: set[tuple[str, float]] = set()

    def _files(self) -> list[Path]:
        return bilog.log_files(self.pattern)

    def collect(self, now: float) -> list[Record]:
        files = self._files()
        if not files:
            return []
        latest = files[-1]
        if self.file is None:  # first start: from the end, the scan covers the history
            self._switch(latest, at_end=True)
            return []
        out: list[Record] = []
        current = next((f for f in files if f.name == self.file), None)
        if current is None:  # our file is gone (renamed): start on the latest one
            self._switch(latest, at_end=False)
            current = latest
        out += self._read(current)
        if current.name != latest.name:  # the month changed: finish the old file, go on
            self._switch(latest, at_end=False)
            out += self._read(latest)
        return out

    def _switch(self, path: Path, at_end: bool) -> None:
        head = path.read_bytes()[:65536] if path.exists() else b""
        self.file, self.encoding = path.name, _encoding(head)[0]
        self.offset = path.stat().st_size if at_end else _encoding(head)[1]
        lines = bilog.split_lines(head.decode(self.encoding, errors="replace"))[:200]
        times = [p[1] for p in (bilog.split_line(x) for x in lines) if p and p[1].lower() != "time"]
        self.fmt = bilog.detect_format(times, bilog.file_month(path))
        self._ai_seen.clear()

    def _read(self, path: Path) -> list[Record]:
        size = path.stat().st_size
        if size < self.offset:  # the file was replaced
            self._switch(path, at_end=False)
        if size == self.offset:
            return []
        with path.open("rb") as f:
            f.seek(self.offset)
            chunk = f.read(min(MAX_READ, size - self.offset))
        newline = "\n".encode(self.encoding)
        end = chunk.rfind(newline)
        if end < 0:
            if len(chunk) >= MAX_READ:  # one line longer than a whole read: skip it
                self.offset += len(chunk)
            return []  # no complete line yet
        complete = chunk[: end + len(newline)]
        self.offset += len(complete)
        lines = bilog.split_lines(complete.decode(self.encoding, errors="replace"))
        if self.fmt is None:  # the file was empty when we first looked at it
            times = [
                p[1] for p in map(bilog.split_line, lines[:200]) if p and p[1].lower() != "time"
            ]
            self.fmt = bilog.detect_format(times, bilog.file_month(path))
        out: list[Record] = []
        for line in lines:
            out += self._line(line)
        return out

    def _line(self, line: str) -> list[Record]:
        parts = bilog.split_line(line)
        if not parts or not self.fmt:
            return []
        level, when, obj, msg = parts
        try:
            t = datetime.strptime(when, self.fmt)
        except ValueError:
            return []
        e = LogEntry(int(level) if level.isdigit() else None, t, obj, msg)
        ts = t.timestamp()  # the log is in this PC's local time
        is_cam = obj.lower() in self.cameras
        subject = f"camera:{self.cameras[obj.lower()]}" if is_cam else ""
        out: list[Record] = []
        for kind, data in classify(e, self.cameras):
            if kind == "retry":
                out.append(Reading(Series("bilog", subject or "item:unknown", "retries"), ts, 1.0))
                continue
            if kind == "login":
                # Counted per minute, not stored one by one: anyone who can reach the web
                # server can write as many login lines as they like.
                metric = "logins_ok" if data and data.get("ok") else "logins_failed"
                where = str((data or {}).get("where") or "unknown").replace(" ", "_")
                out.append(Reading(Series("bilog", f"where:{where}", metric), ts, 1.0))
                continue
            if kind == "ai_check":
                if (subject, ts) in self._ai_seen:  # Faces and Objects lines of one check
                    continue
                self._ai_seen.add((subject, ts))
                if len(self._ai_seen) > 1000:
                    self._ai_seen.clear()
                out.append(Reading(Series("bilog", subject, "ai_ms", "ms"), ts, float(data["ms"])))
            if kind == "folder_over_quota":
                subject = f"folder:{obj.lower()}"
            elif not is_cam and obj in ("App", "AI", "DB"):
                # Only Blue Iris's own names: on login lines the object is a user name.
                data = {**data, "object": obj}
            out.append(Event(int(ts), "bilog", kind, subject, data))
        return out

    def state(self) -> dict[str, Any]:
        return {
            "file": self.file,
            "offset": self.offset,
            "fmt": self.fmt,
            "encoding": self.encoding,
        }

    def restore(self, state: dict[str, Any]) -> None:
        if not state.get("file"):
            return
        self.file, self.offset = str(state["file"]), int(state["offset"])
        self.fmt, self.encoding = state.get("fmt"), str(state.get("encoding") or "utf-8")
