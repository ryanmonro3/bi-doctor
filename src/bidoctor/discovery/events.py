"""Windows event history relevant to Blue Iris stability.

Events are read with ``wevtutil qe ... /f:xml`` (no admin rights needed for the
Application and System logs) and parsed from XML, so the code works in any
Windows display language.
"""

from __future__ import annotations

import re
import subprocess
import sys
import xml.etree.ElementTree as ET
from collections import Counter
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

from bidoctor.core import winpaths

NS = {"e": "http://schemas.microsoft.com/win/2004/08/events/event"}
CRASH_PROVIDER = "Application Error"  # the source Windows writes application crashes under

# (log, XPath filter, maximum events) used by gather_xml().
QUERIES: tuple[tuple[str, str, int], ...] = (
    (
        "Application",
        "*[System[(EventID=1000 or EventID=1001 or EventID=1002)]]"
        " and *[EventData[Data='BlueIris.exe']]",
        2000,
    ),
    (
        "System",
        "*[System[Provider[@Name='Service Control Manager'] and (EventID=7031 or EventID=7034)]]",
        2000,
    ),
    (
        "System",
        "*[System[(EventID=41 or EventID=1074 or EventID=6005 or EventID=6006 or EventID=6008)]]",
        500,
    ),
    ("System", "*[System[Provider[@Name='Microsoft-Windows-Resource-Exhaustion-Detector']]]", 100),
)

FILETIME_EPOCH = datetime(1601, 1, 1, tzinfo=UTC)


@dataclass(frozen=True)
class Event:
    channel: str
    provider: str
    event_id: int
    record_id: int
    time: datetime  # UTC
    data: dict[str, str] = field(default_factory=dict)
    items: tuple[str, ...] = ()  # unnamed <Data> values (older event formats)
    level: int = 0  # 1 critical, 2 error, 3 warning, 4 information


def _text(el: ET.Element | None) -> str:
    return (el.text or "") if el is not None else ""


def parse_events(xml_text: str) -> list[Event]:
    """Parse one or more <Event> elements (wevtutil output, optionally wrapped)."""
    body = re.sub(r"^\s*<\?xml[^>]*>", "", xml_text)
    if not body.lstrip().startswith("<Events"):
        body = f"<Events>{body}</Events>"
    # Input is wevtutil output from this PC (or a fixture); expat in current Python
    # also limits entity expansion.
    root = ET.fromstring(body)  # noqa: S314
    events = []
    for ev in root.iter(f"{{{NS['e']}}}Event"):
        sysel = ev.find("e:System", NS)
        if sysel is None:
            continue
        prov = sysel.find("e:Provider", NS)
        tc = sysel.find("e:TimeCreated", NS)
        stamp = tc.get("SystemTime") if tc is not None else None
        if not stamp:
            continue
        data: dict[str, str] = {}
        items: list[str] = []
        for d in ev.findall("e:EventData/e:Data", NS):
            name = d.get("Name")
            if name:
                data[name] = _text(d)
            else:
                items.append(_text(d))
        events.append(
            Event(
                channel=_text(sysel.find("e:Channel", NS)),
                provider=prov.get("Name", "") if prov is not None else "",
                event_id=int(_text(sysel.find("e:EventID", NS)) or 0),
                record_id=int(_text(sysel.find("e:EventRecordID", NS)) or 0),
                time=parse_system_time(stamp),
                data=data,
                items=tuple(items),
                level=int(_text(sysel.find("e:Level", NS)) or 0),
            )
        )
    return sorted(events, key=lambda e: e.time)


def parse_system_time(stamp: str) -> datetime:
    """'2026-11-21T19:53:02.8896551Z' -> aware UTC datetime (sub-microseconds dropped)."""
    m = re.match(r"(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})(?:\.(\d+))?", stamp)
    if not m:
        raise ValueError(f"bad SystemTime {stamp!r}")
    base = datetime.strptime(m.group(1), "%Y-%m-%dT%H:%M:%S").replace(tzinfo=UTC)
    frac = (m.group(2) or "0")[:6].ljust(6, "0")
    return base + timedelta(microseconds=int(frac))


def filetime(value: str | int) -> datetime | None:
    """Windows FILETIME (100 ns since 1601) as hex string or int -> UTC datetime."""
    try:
        n = int(value, 16) if isinstance(value, str) else int(value)
    except (TypeError, ValueError):
        return None
    if n <= 0:
        return None
    return FILETIME_EPOCH + timedelta(microseconds=n // 10)


def gather_xml() -> str:
    """Run the standard queries on this PC and return the combined XML."""
    if sys.platform != "win32":
        return "<Events></Events>"
    chunks = ["<Events>"]
    for log, query, count in QUERIES:
        p = subprocess.run(
            [
                winpaths.system32("wevtutil.exe"),
                *("qe", log, f"/q:{query}", f"/c:{count}", "/rd:true", "/f:xml"),
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=120,
        )
        if p.returncode == 0:
            chunks.append(p.stdout)
    chunks.append("</Events>")
    return "\n".join(chunks)


# --- interpretation --------------------------------------------------------------


@dataclass(frozen=True)
class Crash:
    time: datetime  # UTC
    app_version: str
    module: str
    exception: str
    offset: str
    process_start: datetime | None
    planned: bool = False  # happened while Windows was shutting down

    @property
    def uptime(self) -> timedelta | None:
        return self.time - self.process_start if self.process_start else None

    @property
    def signature(self) -> str:
        return f"{self.module}+0x{self.offset.lstrip('0') or '0'} ({self.exception})"


@dataclass(frozen=True)
class Shutdown:
    time: datetime
    kind: str  # "planned", "restart-initiated", "unexpected", "boot"
    detail: str = ""


@dataclass
class History:
    crashes: list[Crash]
    service_restarts: list[datetime]
    shutdowns: list[Shutdown]
    low_memory: list[datetime]
    first_event: datetime | None
    last_event: datetime | None

    def by_signature(self) -> Counter[str]:
        return Counter(c.signature for c in self.crashes if not c.planned)

    def unplanned(self) -> list[Crash]:
        return [c for c in self.crashes if not c.planned]


def _norm_offset(s: str) -> str:
    s = (s or "").lower().removeprefix("0x")
    return s.rjust(16, "0") if s else ""


def interpret(events: list[Event], shutdown_window: timedelta = timedelta(minutes=5)) -> History:
    crashes: list[Crash] = []
    restarts: list[datetime] = []
    shutdowns: list[Shutdown] = []
    low_mem: list[datetime] = []
    for e in events:
        # Only Windows' crash reporter: a standard user can write event 1000 from another source.
        if e.channel == "Application" and e.event_id == 1000 and e.provider == CRASH_PROVIDER:
            d = e.data
            if d.get("AppName", "").lower() != "blueiris.exe" and "BlueIris.exe" not in e.items:
                continue
            crashes.append(
                Crash(
                    time=e.time,
                    app_version=d.get("AppVersion", ""),
                    module=d.get("ModuleName", ""),
                    exception=d.get("ExceptionCode", "").lower().removeprefix("0x"),
                    offset=_norm_offset(d.get("FaultingOffset", "")),
                    process_start=filetime(d.get("ProcessCreationTime", "")),
                )
            )
        elif e.provider == "Service Control Manager" and e.event_id in (7031, 7034):
            text = " ".join(e.data.values()) + " " + " ".join(e.items)
            if "blue iris" in text.lower() or "blueiris" in text.lower():
                restarts.append(e.time)
        elif e.event_id == 1074:
            shutdowns.append(Shutdown(e.time, "planned", e.data.get("param1", "")))
        elif e.event_id == 6006:
            shutdowns.append(Shutdown(e.time, "planned", "event log stopped"))
        elif e.event_id in (41, 6008):
            shutdowns.append(Shutdown(e.time, "unexpected", f"event {e.event_id}"))
        elif e.event_id == 6005:
            shutdowns.append(Shutdown(e.time, "boot"))
        elif e.provider == "Microsoft-Windows-Resource-Exhaustion-Detector":
            low_mem.append(e.time)

    planned = [s.time for s in shutdowns if s.kind == "planned"]
    marked = [
        replace(c, planned=any(abs(c.time - t) <= shutdown_window for t in planned))
        for c in crashes
    ]
    times = [e.time for e in events]
    return History(
        crashes=marked,
        service_restarts=restarts,
        shutdowns=shutdowns,
        low_memory=low_mem,
        first_event=min(times) if times else None,
        last_event=max(times) if times else None,
    )


def load_history(xml_path: Path | None = None) -> History:
    text = Path(xml_path).read_text(encoding="utf-8-sig") if xml_path else gather_xml()
    return interpret(parse_events(text))
