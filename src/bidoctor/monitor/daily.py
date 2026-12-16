"""The daily report: one local day of the monitor's data, as ``daily.json`` and ``daily.html``.

Built from the store only (like crash pages). Written by the monitor shortly after
00:05 for the day before, or by ``bidoctor report daily``. Kept for a year.
"""

from __future__ import annotations

import json
import shutil
from collections import Counter
from datetime import date, datetime, timedelta
from pathlib import Path
from statistics import median
from typing import Any

from bidoctor import __version__
from bidoctor.analysis import triage
from bidoctor.analysis.trends import trend_rows
from bidoctor.build import build_info
from bidoctor.monitor.store import DAY, Event, Store
from bidoctor.monitor.summary import Sample, percentile

DAILY_SCHEMA = "bi-doctor/daily"
DAILY_SCHEMA_VERSION = 1
KEEP_DAYS = 365
ERROR_KINDS = ("decoder_issue", "db_issue", "ai_error")
SYSTEM_KINDS = ("hardware_error", "hardware_corrected", "display_reset", "disk_error",
                "low_memory", "unexpected_shutdown")  # fmt: skip


def day_bounds(day: date) -> tuple[int, int]:
    """Local midnight to midnight as UTC seconds (23 or 25 hours on daylight-saving days)."""
    start = datetime(day.year, day.month, day.day)
    return int(start.timestamp()), int((start + timedelta(days=1)).timestamp())


def _weighted(samples: list[Sample]) -> float | None:
    n = sum(s.n for s in samples if s.value is not None)
    if not n:
        return None
    return sum(s.n * s.value for s in samples if s.value is not None) / n


def _r(v: float | None, digits: int = 1) -> float | None:
    return None if v is None else round(v, digits)


def _by_subject(store: Store, metric: str, source: str, lo: int, hi: int) -> dict[str, list]:
    out: dict[str, list[Sample]] = {}
    for s in store.samples(metric, None, lo, hi, source=source):
        out.setdefault(s.series.subject_key, []).append(s)
    return out


def _name(names: dict[str, str], key: str) -> str:
    return names.get(key) or key.split(":", 1)[-1]


def build_daily(
    store: Store,
    day: date,
    names: dict[str, str] | None = None,
    folder_limits: dict[str, dict[str, float | None]] | None = None,
) -> dict[str, Any]:
    names = names or {}
    folder_limits = folder_limits or {}
    lo, hi = day_bounds(day)
    events = store.events(None, lo, hi)
    by_kind: dict[str, list[Event]] = {}
    for e in events:
        by_kind.setdefault(e.kind, []).append(e)

    loss = _by_subject(store, "loss_pct", "ping", lo, hi)
    rtt = _by_subject(store, "rtt_ms", "ping", lo, hi)
    port = _by_subject(store, "port_ok_pct", "port", lo, hi)
    fps = _by_subject(store, "fps", "api", lo, hi)
    bps = _by_subject(store, "bps", "api", lo, hi)
    bps2 = _by_subject(store, "bps2", "api", lo, hi)
    covered = {s.ts for samples in loss.values() for s in samples}

    keys = {k for k in (*loss, *fps) if k.startswith("camera:")}
    keys |= {e.subject_key for e in events if e.subject_key.startswith("camera:")}
    keys |= {k for k in names if k.startswith("camera:")}

    def link(key: str) -> dict[str, Any]:
        sent = sum(s.n for s in loss.get(key, []))
        p95s = [s.p95 for s in rtt.get(key, []) if s.p95 is not None]
        checks = sum(s.n for s in port.get(key, []))
        return {
            "pings": sent,
            "loss_pct": _r(_weighted(loss.get(key, []))),
            "rtt_ms": _r(_weighted(rtt.get(key, []))),
            "rtt_p95_ms": _r(percentile(p95s, 95)) if p95s else None,
            "port_ok_pct": _r(_weighted(port.get(key, []))) if checks else None,
        }

    def count(kind: str, key: str) -> int:
        return sum(1 for e in by_kind.get(kind, []) if e.subject_key == key)

    cameras = []
    for key in sorted(keys, key=lambda k: _name(names, k).lower()):
        ai = [e.data.get("ms") for e in by_kind.get("ai_check", []) if e.subject_key == key]
        ai = [int(v) for v in ai if isinstance(v, (int, float))]
        f = fps.get(key, [])
        mins = [s.value for s in f if s.value is not None]
        no_signal = sum(
            int((e.data or {}).get("added") or 0)
            for e in by_kind.get("no_signal_count", [])
            if e.subject_key == key
        )
        down_s = sum(
            int((e.data or {}).get("down_s") or 0)
            for e in by_kind.get("camera_up", []) + by_kind.get("camera_down_ended", [])
            if e.subject_key == key
        )
        cameras.append(
            {
                "subject": key,
                "name": _name(names, key),
                "stream_losses": count("stream_loss", key),
                "no_signal_api": no_signal,
                "reconnects": count("reconnected", key),
                "offline": count("camera_down", key),
                "offline_minutes": round(down_s / 60),
                "fps": _r(_weighted(f)),
                "fps_lowest_minute": _r(min(mins)) if mins else None,
                "main_mbit": _r((_weighted(bps.get(key, [])) or 0) * 8 / 1e6, 2)
                if bps.get(key)
                else None,
                "sub_mbit": _r((_weighted(bps2.get(key, [])) or 0) * 8 / 1e6, 2)
                if bps2.get(key)
                else None,
                "link": link(key),
                "ai_checks": len(ai),
                "ai_median_ms": round(median(ai)) if ai else None,
                "ai_p95_ms": round(percentile([float(x) for x in ai], 95) or 0) if ai else None,
            }
        )
    devices = [
        {"subject": k, "name": _name(names, k), "link": link(k)}
        for k in sorted(loss)
        if k.startswith("device:")
    ]

    crashes = []
    for e in by_kind.get("crash", []):
        near = store.events("planned_shutdown", e.ts - 300, e.ts + 301)
        crashes.append(
            {
                "ts": e.ts,
                "time": datetime.fromtimestamp(e.ts).strftime("%H:%M:%S"),
                "signature": (e.data or {}).get("signature"),
                "during_shutdown": bool(near),
                "page": datetime.fromtimestamp(e.ts).strftime("%Y%m%d-%H%M%S"),
            }
        )

    memory = _memory(store, lo, hi)
    folders = []
    used = _by_subject(store, "used_mb", "api", lo, hi)
    age = _by_subject(store, "age_h", "api", lo, hi)
    for key in sorted(set(used) | set(age)):
        lim = folder_limits.get(key, {})
        last_used = used[key][-1].value if used.get(key) else None
        last_age = age[key][-1].value if age.get(key) else None
        folders.append(
            {
                "subject": key,
                "name": key.split(":", 1)[-1],
                "used_gb": _r(last_used / 1024) if last_used is not None else None,
                "size_limit_gb": lim.get("size_limit_gb"),
                "oldest_hours": _r(last_age, 0),
                "age_limit_hours": lim.get("age_limit_hours"),
                "over_quota_deletes": count("folder_over_quota", key),
            }
        )

    tracked = {f.key: f for f in store.findings()}

    def finding(e: Event) -> dict[str, Any]:
        t = tracked.get(e.subject_key)
        return {
            "key": e.subject_key,
            "rule_id": (e.data or {}).get("rule_id"),
            "title": t.title if t else "",
            "subject": t.subject if t else "",
            "severity": (e.data or {}).get("severity") or (t.severity if t else ""),
        }

    open_now = [f for f in tracked.values() if f.state == "open" and not f.muted]
    return {
        "schema": DAILY_SCHEMA,
        "schema_version": DAILY_SCHEMA_VERSION,
        "bi_doctor": __version__,
        "bi_doctor_build": build_info(),
        "date": day.isoformat(),
        "from": lo,
        "to": hi,
        "coverage_pct": round(100 * len(covered) * 60 / (hi - lo), 1),
        "cameras": cameras,
        # How many times (nearly) every camera lost its stream within a minute: the PC or
        # its own network connection, not each camera's link.
        "same_moment_losses": triage.same_moments(
            {
                c["subject"]: [
                    e.ts for e in by_kind.get("stream_loss", []) if e.subject_key == c["subject"]
                ]
                for c in cameras
            },
            len(cameras),
            [e.ts for k in ("bi_started", "bi_restarted_after_crash") for e in by_kind.get(k, [])],
        ),  # fmt: skip
        "devices": devices,
        # The 7 days up to the end of this day against the 14 before, per series; only the
        # ones that changed. Empty with under 10 days of history.
        "trends": [
            {**r, "name": _name(names, r["subject"])}
            for r in trend_rows(store, hi)
            if r["verdict"] != "same"
        ],
        "crashes": crashes,
        "blue_iris_starts": len(by_kind.get("bi_started", []))
        + len(by_kind.get("bi_restarted_after_crash", [])),
        "errors": {
            kind: dict(
                Counter(str((e.data or {}).get("kind") or kind) for e in by_kind.get(kind, []))
            )
            for kind in ERROR_KINDS
        },
        "system_events": {k: len(by_kind.get(k, [])) for k in SYSTEM_KINDS if by_kind.get(k)},
        "memory": memory,
        "folders": folders,
        "settings_changes": [
            {
                "ts": e.ts,
                "kind": e.kind,
                "paths": [str(c.get("path")) for c in (e.data or {}).get("changes", [])][:20],
            }
            for e in events
            if e.source == "settings" and e.kind.endswith("_changed")
        ],
        "notes": [{"ts": n.ts, "text": n.text} for n in store.notes(lo, hi)],
        "findings": {
            "opened": [finding(e) for e in by_kind.get("finding_opened", [])],
            "resolved": [finding(e) for e in by_kind.get("finding_resolved", [])],
            "open_at_end": len(open_now),
        },
    }


def _memory(store: Store, lo: int, hi: int) -> dict[str, Any]:
    def series(metric: str) -> list[Sample]:
        return store.samples(metric, "system:memory", lo, hi, source="perf")

    commit, ram, limit = series("commit_pct"), series("ram_pct"), series("commit_limit_gb")
    peaks = [s.max if s.max is not None else s.value for s in commit if s.value is not None]
    limits = [s.value for s in limit if s.value is not None]
    ram_peaks = [s.max if s.max is not None else s.value for s in ram if s.value is not None]
    return {
        "commit_pct": _r(_weighted(commit)),
        "commit_pct_max": _r(max(peaks)) if peaks else None,
        "minutes_over_90": sum(1 for v in peaks if v >= 90),
        "ram_pct": _r(_weighted(ram)),
        "ram_pct_max": _r(max(ram_peaks)) if ram_peaks else None,
        "commit_limit_gb_min": _r(min(limits)) if limits else None,
        "commit_limit_gb_max": _r(max(limits)) if limits else None,
    }


def headline(d: dict[str, Any]) -> list[str]:
    out = []
    real = [c for c in d["crashes"] if not c["during_shutdown"]]
    out.append(
        "No Blue Iris crash."
        if not real
        else f"Blue Iris crashed {len(real)} time{'s' if len(real) != 1 else ''}."
    )
    worst = sorted(d["cameras"], key=lambda c: -(c["stream_losses"] + c["no_signal_api"]))
    worst = [c for c in worst if c["stream_losses"] + c["no_signal_api"]][:3]
    if worst:
        out.append(
            "Most stream losses: "
            + ", ".join(f"{c['name']} ({c['stream_losses'] + c['no_signal_api']})" for c in worst)
            + "."
        )
    else:
        out.append("No camera lost its stream.")
    same = triage.same_moment_line(int(d.get("same_moment_losses") or 0))
    if same:
        out.append(same)
    f = d["findings"]
    if f["opened"] or f["resolved"]:
        out.append(f"Findings: {len(f['opened'])} new, {len(f['resolved'])} resolved.")
    mem = d.get("memory") or {}
    if (mem.get("commit_pct_max") or 0) >= 90:
        grew = mem.get("commit_limit_gb_min"), mem.get("commit_limit_gb_max")
        extra = (
            f" (Windows raised the limit from {grew[0]:.1f} to {grew[1]:.1f} GB)"
            if None not in grew and grew[1] - grew[0] >= 0.5
            else ""
        )
        out.append(
            f"Memory reached {mem['commit_pct_max']:.0f}% of its limit, "
            f"{mem['minutes_over_90']} minutes above 90%{extra}."
        )
    if d["coverage_pct"] < 95:
        out.append(f"The monitor recorded {d['coverage_pct']:.0f}% of the day.")
    return out


def folder_name(day: date) -> str:
    return day.isoformat()


def write_daily(data: dict[str, Any], reports_dir: Path) -> Path:
    from bidoctor.report.daily_html import render

    folder = Path(reports_dir) / "daily" / data["date"]
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "daily.json").write_text(json.dumps(data, indent=1, default=str), encoding="utf-8")
    (folder / "daily.html").write_text(render(data), encoding="utf-8")
    return folder / "daily.html"


def prune(reports_dir: Path, today: date, days: int = KEEP_DAYS) -> int:
    root = Path(reports_dir) / "daily"
    if not root.is_dir():
        return 0
    removed = 0
    for d in root.iterdir():
        try:
            when = date.fromisoformat(d.name)
        except ValueError:
            continue
        if d.is_dir() and (today - when).days > days:
            shutil.rmtree(d, ignore_errors=True)
            removed += 1
    return removed


def has_data(store: Store, day: date) -> bool:
    lo, hi = day_bounds(day)
    return bool(store.samples("loss_pct", None, lo, min(hi, lo + DAY), source="ping")[:1])
