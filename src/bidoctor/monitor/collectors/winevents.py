"""Windows event logs: Blue Iris crashes and restarts, shutdowns, hardware and driver errors.

Every minute, asks each log only for records newer than the last one seen
(``EventRecordID``), with ``wevtutil`` as the scan does, and keeps the events that
matter. On first start it begins at the newest record: the scan covers the history.
"""

from __future__ import annotations

import subprocess
import sys
from collections.abc import Callable
from typing import Any

from bidoctor.core import winpaths
from bidoctor.discovery.events import CRASH_PROVIDER, _norm_offset, filetime, parse_events
from bidoctor.discovery.events import Event as WinEvent
from bidoctor.monitor.runtime import Collector, Record
from bidoctor.monitor.store import Event

CHANNELS = ("Application", "System")
MAX_EVENTS = 2000
DISK_PROVIDERS = {"disk", "stornvme", "storahci", "Microsoft-Windows-Ntfs"}


def run_wevtutil(channel: str, query: str, count: int, newest_first: bool) -> str:
    if sys.platform != "win32":
        return ""
    args = [
        winpaths.system32("wevtutil.exe"),
        "qe",
        channel,
        f"/q:{query}",
        f"/c:{count}",
        "/f:xml",
    ]
    if newest_first:
        args.append("/rd:true")
    p = subprocess.run(
        args, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60,
        stdin=subprocess.DEVNULL,
    )  # fmt: skip
    return p.stdout if p.returncode == 0 else ""


def classify(e: WinEvent) -> tuple[str, dict[str, Any]] | None:
    """The monitor's event kind and data for a Windows event, or None to skip it."""
    if e.channel == "Application":
        if (
            e.event_id == 1000
            and e.provider == CRASH_PROVIDER
            and (e.data.get("AppName", "").lower() == "blueiris.exe" or "BlueIris.exe" in e.items)
        ):
            d = e.data
            started = filetime(d.get("ProcessCreationTime", ""))
            offset = _norm_offset(d.get("FaultingOffset", "")).lstrip("0") or "0"
            code = d.get("ExceptionCode", "").lower().removeprefix("0x")
            return "crash", {
                "signature": f"{d.get('ModuleName', '')}+0x{offset} ({code})",  # as in STB-002
                "version": d.get("AppVersion", ""),
                "uptime_s": round((e.time - started).total_seconds()) if started else None,
            }
        return None
    if e.provider == "Service Control Manager" and e.event_id in (7031, 7034):
        text = (" ".join(e.data.values()) + " " + " ".join(e.items)).lower()
        return ("service_restart", {}) if "blue iris" in text or "blueiris" in text else None
    if e.event_id in (41, 6008) and e.provider in ("Microsoft-Windows-Kernel-Power", "EventLog"):
        return "unexpected_shutdown", {"event": e.event_id}
    if e.event_id == 6005 and e.provider == "EventLog":
        return "boot", {}
    if (e.event_id == 1074 and e.provider == "User32") or (
        e.event_id == 6006 and e.provider == "EventLog"
    ):
        return "planned_shutdown", {"event": e.event_id}
    if e.provider == "Microsoft-Windows-Resource-Exhaustion-Detector":
        return "low_memory", {}
    if e.provider == "Microsoft-Windows-WHEA-Logger":
        return ("hardware_error" if 1 <= e.level <= 2 else "hardware_corrected"), {
            "event": e.event_id
        }
    if e.provider == "Display" and e.event_id == 4101:
        return "display_reset", {}
    if e.provider in DISK_PROVIDERS and 1 <= e.level <= 3:
        return "disk_error", {"provider": e.provider, "event": e.event_id}
    return None


class WinEventsCollector(Collector):
    name = "winevents"
    interval = 60.0

    def __init__(self, wevtutil: Callable[[str, str, int, bool], str] = run_wevtutil) -> None:
        self.wevtutil = wevtutil
        self.last: dict[str, int] = {}

    def _newest(self, channel: str) -> int:
        events = parse_events(self.wevtutil(channel, "*", 1, True) or "<Events/>")
        return events[-1].record_id if events else 0

    def collect(self, now: float) -> list[Record]:
        out: list[Record] = []
        for ch in CHANNELS:
            if ch not in self.last:  # first start: from now on
                self.last[ch] = self._newest(ch)
                continue
            found = parse_events(
                self.wevtutil(ch, f"*[System[EventRecordID>{self.last[ch]}]]", MAX_EVENTS, False)
                or "<Events/>"
            )
            if not found:
                if self._newest(ch) < self.last[ch]:  # the log was cleared: numbers restarted
                    self.last[ch] = 0
                continue
            for e in found:
                self.last[ch] = max(self.last[ch], e.record_id)
                kind = classify(e)
                if kind:
                    out.append(Event(int(e.time.timestamp()), "winevents", kind[0], "", kind[1]))
        return out

    def state(self) -> dict[str, Any]:
        return {"last": self.last}

    def restore(self, state: dict[str, Any]) -> None:
        if isinstance(state.get("last"), dict):
            self.last = {str(k): int(v) for k, v in state["last"].items() if k in CHANNELS}
