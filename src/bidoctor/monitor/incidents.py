"""Crash pages: what the monitor recorded from 30 minutes before a Blue Iris crash to 5 after.

``build_crash`` reads the store only, so a page can be built again later (or on
another PC with a copy of ``monitor.db``). ``write_crash`` writes ``crash.json``
(format ``bi-doctor/crash``, docs/formats.md) and ``crash.html`` to
``reports\\crashes\\<local time>``; ``prune`` keeps a year and at most 500 pages.
"""

from __future__ import annotations

import json
import shutil
from datetime import datetime
from pathlib import Path
from typing import Any

from bidoctor import __version__
from bidoctor.build import build_info
from bidoctor.monitor.store import DAY, Event, Store

CRASH_SCHEMA = "bi-doctor/crash"
CRASH_SCHEMA_VERSION = 1
BEFORE = 1800  # seconds of timeline before the crash
AFTER = 300  # and after it
SHUTDOWN_WINDOW = 300  # a crash this close to a planned shutdown is part of the shutdown
JUST_BEFORE = 60  # a stream loss this soon before a crash is called out first
MEMORY_HIGH = 90  # % of the commit limit in the 5 minutes before a crash that is called out
KEEP_PAGES = 500
KEEP_DAYS = 365
MAX_EVENTS = 1000

# (source, metric, label, unit) in the order the page shows them.
METRICS = (
    ("ping", "loss_pct", "Ping loss", "%"),
    ("ping", "rtt_ms", "Ping time", "ms"),
    ("port", "port_ok_pct", "Stream port answering", "%"),
    ("api", "fps", "Frame rate", "fps"),
    ("api", "bps", "Main stream bitrate", "B/s"),
    ("api", "bps2", "Sub stream bitrate", "B/s"),
    ("bilog", "retries", "Reconnect attempts", "per minute"),
    ("bilog", "ai_ms", "AI check time", "ms"),
    ("perf", "cpu_pct", "Blue Iris CPU", "%"),
    ("perf", "private_mb", "Blue Iris memory", "MB"),
    ("perf", "handles", "Blue Iris handles", ""),
    ("perf", "gpu_decode_pct", "GPU video decode", "%"),
    ("perf", "gpu_3d_pct", "GPU 3D", "%"),
    ("perf", "gpu_compute_pct", "GPU compute", "%"),
    ("perf", "gpu_mem_mb", "GPU memory", "MB"),
    ("perf", "commit_pct", "Memory committed (share of the limit)", "%"),
    ("perf", "commit_limit_gb", "Commit limit (RAM + page file)", "GB"),
    ("perf", "ram_pct", "RAM in use", "%"),
    ("api", "cpu_pct", "CPU (Blue Iris's own figure)", "%"),
    ("api", "mem_mb", "Memory (Blue Iris's own figure)", "MB"),
)
SYSTEM_KINDS = {
    "hardware_error", "hardware_corrected", "display_reset", "disk_error", "low_memory",
    "unexpected_shutdown",
}  # fmt: skip
# Stream evidence per camera, kept apart: what the Blue Iris log recorded (with its own time)
# and what the API's no-signal counter showed (only known to lie between two polls; Blue Iris
# does not always write a log line for it).
LOG_KINDS = {"stream_loss": "loss", "reconnected": "reconnect", "connect_failed": "failed"}


def folder_name(ts: int) -> str:
    return datetime.fromtimestamp(ts).strftime("%Y%m%d-%H%M%S")


def during_shutdown(store: Store, ts: int) -> bool:
    near = store.events("planned_shutdown", ts - SHUTDOWN_WINDOW, ts + SHUTDOWN_WINDOW + 1)
    return bool(near)


def unplanned_crashes(store: Store, since: int, until: int) -> list[Event]:
    return [c for c in store.events("crash", since, until) if not during_shutdown(store, c.ts)]


def _name(names: dict[str, str], key: str) -> str:
    if not key:
        return ""
    return names.get(key) or key.split(":", 1)[-1]


def build_crash(store: Store, crash: Event, names: dict[str, str] | None = None) -> dict[str, Any]:
    """The page's data. ``names`` maps subject keys (camera:pool) to display names."""
    names = names or {}
    ts = int(crash.ts)
    lo, hi = ts - BEFORE, ts + AFTER + 1
    series = []
    for source, metric, label, unit in METRICS:
        by_subject: dict[str, list[list[float | None]]] = {}
        for s in store.samples(metric, None, lo - 60, hi, source=source):
            by_subject.setdefault(s.series.subject_key, []).append([s.ts, s.value, s.max])
        for subject, points in sorted(by_subject.items(), key=lambda kv: _name(names, kv[0])):
            series.append(
                {
                    "source": source,
                    "metric": metric,
                    "label": label,
                    "unit": unit,
                    "subject": subject,
                    "name": _name(names, subject),
                    "points": points,
                }
            )
    events = [e for e in store.events(None, lo, hi) if e.source != "findings"]
    events = [e for e in events if not (e.kind == "crash" and e.ts == ts)]
    summary = _just_before(events, ts, names, _memory_before(series, ts), _memory_seen(series))
    if len(events) > MAX_EVENTS:  # keep the rows nearest the crash; the summary used them all
        events = sorted(
            sorted(events, key=lambda e: abs(e.ts - ts))[:MAX_EVENTS], key=lambda e: e.ts
        )
    return {
        "schema": CRASH_SCHEMA,
        "schema_version": CRASH_SCHEMA_VERSION,
        "bi_doctor": __version__,
        "bi_doctor_build": build_info(),
        "crash": {
            "ts": ts,
            "time": datetime.fromtimestamp(ts).astimezone().isoformat(),
            "signature": (crash.data or {}).get("signature"),
            "version": (crash.data or {}).get("version"),
            "uptime_s": (crash.data or {}).get("uptime_s"),
            "during_shutdown": during_shutdown(store, ts),
        },
        "window": {"from": lo, "to": hi - 1},
        "just_before": summary,
        "series": series,
        "events": [
            {
                "ts": e.ts,
                "offset_s": e.ts - ts,
                "source": e.source,
                "kind": e.kind,
                "subject": e.subject_key,
                "name": _name(names, e.subject_key),
                "data": e.data or {},
            }
            for e in events
        ],
        "notes": [{"ts": n.ts, "offset_s": n.ts - ts, "text": n.text} for n in store.notes(lo, hi)],
    }


def _memory_before(series: list[dict[str, Any]], ts: int) -> float | None:
    """Highest share of the commit limit in use in the 5 minutes before the crash."""
    peaks = [
        p[2] if p[2] is not None else p[1]
        for s in series
        if s["metric"] == "commit_pct"
        for p in s["points"]
        if ts - 360 <= p[0] <= ts and p[1] is not None
    ]
    return round(max(peaks), 1) if peaks else None


def _memory_seen(series: list[dict[str, Any]]) -> bool:
    return any(s["metric"] == "commit_pct" and s["points"] for s in series)


def _just_before(
    events: list[Event],
    ts: int,
    names: dict[str, str],
    memory_pct: float | None = None,
    memory_seen: bool = False,
) -> dict[str, Any]:
    cams: dict[str, dict[str, Any]] = {}

    def entry(key: str) -> dict[str, Any]:
        return cams.setdefault(
            key,
            {"subject": key, "name": _name(names, key), "stream_losses": 0,
             "last_stream_loss_s": None, "last_reconnect_s": None, "failed_connections": 0,
             "last_failed_s": None, "api_no_signal": []},
        )  # fmt: skip

    for e in events:
        if not e.subject_key.startswith("camera:"):
            continue
        kind = LOG_KINDS.get(e.kind)
        if kind and e.ts <= ts:
            c = entry(e.subject_key)
            if kind == "loss":
                c["stream_losses"] += 1
                c["last_stream_loss_s"] = ts - e.ts
            elif kind == "reconnect":
                c["last_reconnect_s"] = ts - e.ts
            else:
                c["failed_connections"] += 1
                c["last_failed_s"] = ts - e.ts
        elif e.kind == "no_signal_count":
            d = e.data or {}
            start = d.get("from") if isinstance(d.get("from"), int) else None
            end = d.get("to") if isinstance(d.get("to"), int) else e.ts
            if start is not None and start > ts:
                continue  # entirely after the crash
            if start is None and end > ts:
                continue  # no window known, seen after the crash: cannot place it
            entry(e.subject_key)["api_no_signal"].append({
                "added": d.get("added"),
                "from_s": None if start is None else ts - start,  # seconds before the crash
                "to_s": ts - end,  # negative when the window ends after the crash
                "spans_crash": end > ts,
                "matches_log_loss": False,
            })  # fmt: skip
    # A log loss inside an API window is the same episode seen twice, not two losses.
    log_losses: dict[str, list[int]] = {}
    for e in events:
        if e.kind == "stream_loss":
            log_losses.setdefault(e.subject_key, []).append(e.ts)
    for key, c in cams.items():
        for w in c["api_no_signal"]:
            lo = ts - w["from_s"] if w["from_s"] is not None else None
            hi = ts - w["to_s"]
            w["matches_log_loss"] = any(
                (lo is None or t >= lo - 5) and t <= hi + 5 for t in log_losses.get(key, [])
            )

    def nearest(c: dict[str, Any]) -> float:
        vals = [c["last_stream_loss_s"], c["last_reconnect_s"], c["last_failed_s"]]
        vals += [w["to_s"] if w["to_s"] >= 0 else 0 for w in c["api_no_signal"]]
        return min([v for v in vals if v is not None] + [10**9])

    cameras = sorted(cams.values(), key=nearest)
    before = [e for e in events if e.ts <= ts]
    ai = [e for e in before if e.kind == "ai_check"]
    last_ai = None
    if ai:
        e = ai[-1]
        last_ai = {"name": _name(names, e.subject_key), "seconds_before": ts - e.ts,
                   "ms": (e.data or {}).get("ms")}  # fmt: skip
    system = [
        {"kind": e.kind, "offset_s": e.ts - ts, "data": e.data or {}}
        for e in events
        if e.kind in SYSTEM_KINDS
    ]
    settings = [
        {"kind": e.kind, "offset_s": e.ts - ts, "changes": (e.data or {}).get("changes", [])}
        for e in before
        if e.kind.endswith("_changed") and e.source == "settings"
    ]
    return {
        "headline": _headline(cameras, system, settings, memory_pct, memory_seen),
        "cameras": cameras,
        "last_ai_check": last_ai,
        "system_events": system,
        "settings_changes": settings,
        "memory_pct": memory_pct,
        "memory_recorded": memory_seen,
    }


def _headline(cameras, system, settings, memory_pct=None, memory_seen=False) -> list[str]:
    out = []
    if memory_pct is not None and memory_pct >= MEMORY_HIGH:
        out.append(f"Memory was {memory_pct:.0f}% committed (of RAM plus page file) just before.")
    for c in cameras:
        loss, back, failed = c["last_stream_loss_s"], c["last_reconnect_s"], c["last_failed_s"]
        if loss is not None and loss <= JUST_BEFORE:
            out.append(f"{c['name']} lost its stream {loss} s before the crash (Blue Iris log).")
        elif back is not None and back <= JUST_BEFORE:
            out.append(f"{c['name']} reconnected {back} s before the crash (Blue Iris log).")
        elif failed is not None and failed <= JUST_BEFORE:
            out.append(
                f"{c['name']} failed to connect {failed} s before the crash (Blue Iris log)."
            )
        for w in c["api_no_signal"]:
            if w["matches_log_loss"] or w["to_s"] > JUST_BEFORE:
                continue
            n = w["added"] or 1
            what = f"{n} no-signal event{'s' if n != 1 else ''}"
            if w["spans_crash"]:
                out.append(
                    f"Blue Iris counted {what} for {c['name']} between "
                    f"{w['from_s']} s before and {-w['to_s']} s after the crash (web API); "
                    "it may have come after the crash."
                    if w["from_s"] is not None
                    else f"Blue Iris counted {what} for {c['name']} around the crash (web API)."
                )
            elif w["from_s"] is not None:
                out.append(
                    f"Blue Iris counted {what} for {c['name']} between {w['from_s']} and "
                    f"{w['to_s']} s before the crash (web API, polled every 15 s)."
                )
    for e in system:
        if e["offset_s"] <= 0:
            out.append(f"Windows reported {e['kind'].replace('_', ' ')} {-e['offset_s']} s before.")
    if settings:
        out.append(f"Settings changed {-settings[-1]['offset_s'] // 60} min before the crash.")
    if not out:
        memory = (
            "memory was not near its limit"
            if memory_seen
            else "memory was not recorded at that time"
        )
        out.append(
            "Nothing recorded in the minute before the crash: no stream loss, reconnect, "
            f"hardware or driver event; {memory}."
        )
    return out


def write_crash(data: dict[str, Any], reports_dir: Path) -> Path:
    from bidoctor.report.crash_html import render

    folder = Path(reports_dir) / "crashes" / folder_name(int(data["crash"]["ts"]))
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "crash.json").write_text(json.dumps(data, indent=1, default=str), encoding="utf-8")
    (folder / "crash.html").write_text(render(data), encoding="utf-8")
    return folder / "crash.html"


def prune(reports_dir: Path, now: float, keep: int = KEEP_PAGES, days: int = KEEP_DAYS) -> int:
    """Delete crash pages older than ``days`` and beyond the newest ``keep``."""
    root = Path(reports_dir) / "crashes"
    if not root.is_dir():
        return 0
    pages = []
    for d in root.iterdir():
        try:
            when = datetime.strptime(d.name, "%Y%m%d-%H%M%S").timestamp()
        except ValueError:
            continue  # not ours
        if d.is_dir():
            pages.append((when, d))
    pages.sort(reverse=True)
    removed = 0
    for i, (when, d) in enumerate(pages):
        if i >= keep or when < now - days * DAY:
            shutil.rmtree(d, ignore_errors=True)
            removed += 1
    return removed
