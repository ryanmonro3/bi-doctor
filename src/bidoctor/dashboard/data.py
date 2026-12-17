"""The ``bi-doctor/dashboard`` document (schema version 1), from a read-only store.

Three ranges, each with its own resolution: the last 24 hours per minute, the last 7
days per 15 minutes (mean, min and max of the minutes) and the last 30 days per hour
(from the hourly summaries). Series are dense arrays with ``null`` where there was no
data: a gap stays a gap and is never drawn over. Events keep only the fields listed in
EVENT_FIELDS, so no address, log line or raw setting value can reach the page.
"""

from __future__ import annotations

import math
import time
from datetime import UTC, datetime
from typing import Any

from bidoctor import __version__
from bidoctor.analysis.changes import MAX_WINDOW_DAYS, changes_report
from bidoctor.analysis.trends import SPAN, load_history, trend_rows
from bidoctor.core import timefmt
from bidoctor.monitor.summary import Sample, Series

SCHEMA = "bi-doctor/dashboard"
SCHEMA_VERSION = 1
MINUTE, HOUR, DAY = 60, 3600, 86400
# name: (seconds covered, step in seconds, from the hourly table); the longest range can
# be made longer (build(days=...)), up to the hourly summaries' year.
RANGES: dict[str, tuple[int, int, bool]] = {
    "24h": (DAY, MINUTE, False),
    "7d": (7 * DAY, 15 * MINUTE, False),
    "30d": (30 * DAY, HOUR, True),
}
MIN_DAYS, MAX_DAYS = 8, 365
CHANGES_DAYS = 60  # how far back the dashboard looks for changes
# A stretch without samples this long or longer is a gap in coverage.
GAP_MINUTES = 3
# Sources whose own gaps are shown (the monitor was running but this source was not seen).
GAP_SOURCES = ("ping", "api", "perf")
# Series left out: per-login counts are a security detail the dashboard does not show.
SKIP_METRICS = {"logins_ok", "logins_failed"}
# Events on the page, and the only data fields each keeps.
EVENT_FIELDS: dict[str, tuple[str, ...]] = {
    "crash": ("signature", "uptime_s", "version"),
    "planned_shutdown": (),
    "boot": (),
    "unexpected_shutdown": (),
    "hardware_error": (),
    "hardware_corrected": (),
    "display_reset": (),
    "disk_error": ("event",),
    "low_memory": (),
    "bi_started": ("version",),
    "bi_restarted_after_crash": ("version",),
    "bi_stopped": (),
    "camera_down": (),  # Blue Iris's error text can name hosts or addresses
    "camera_up": ("down_s", "unobserved_s"),
    "camera_down_ended": ("down_s", "reason"),
    "stream_loss": (),
    "reconnected": (),
    "connect_failed": (),
    "no_signal_count": ("added", "from", "to"),
    "ai_error": ("kind",),
    "decoder_issue": ("kind",),
    "db_issue": ("kind",),
    "log_gap": ("reason",),
    "clock_jump": ("seconds",),
    "web_unreachable": (),
    "web_back": ("down_s",),
    "profile_changed": ("old", "new"),
    "finding_opened": ("rule_id", "severity", "muted"),
    "finding_resolved": ("rule_id",),
    "daily_report": ("date",),
}
MAX_TEXT = 120  # longest text kept in an event field


def build(
    store: Any,
    now: int | None = None,
    *,
    names: dict[str, str] | None = None,
    connections: dict[str, str] | None = None,
    days: int = 30,
) -> dict[str, Any]:
    """The document for the ranges ending at ``now`` (UTC seconds; default: the newest
    sample). ``names``: subject key -> display name. ``connections``: subject key ->
    "wifi" or "wired". ``days``: length of the longest range (hourly), 8 to 365."""
    if not MIN_DAYS <= days <= MAX_DAYS:
        raise ValueError(f"days must be from {MIN_DAYS} to {MAX_DAYS}")
    ranges = dict(RANGES)
    del ranges["30d"]
    ranges[f"{days}d"] = (days * DAY, HOUR, True)
    latest = store.latest_sample_ts()
    if now is None:  # the newest sample, or now if the monitor has not saved any yet
        now = latest + MINUTE if latest else int(time.time()) // MINUTE * MINUTE
    now = int(now)
    longest = max(span for span, _, _ in ranges.values())
    series = [s for s in store.series_list() if s.metric not in SKIP_METRICS]
    events = [_event(e) for e in store.events(since=now - longest, until=now)]
    # Trends and the before/after of recent changes read one history: the changes of the
    # last CHANGES_DAYS (or the range, if shorter) and the week before each.
    horizon = min(longest, CHANGES_DAYS * DAY)
    history = load_history(store, now - max(horizon + MAX_WINDOW_DAYS * DAY, SPAN), now)
    return {
        "schema": SCHEMA,
        "schema_version": SCHEMA_VERSION,
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "bi_doctor": __version__,
        "clock": timefmt.current(),
        "now": now,
        "newest_sample": latest,
        "names": dict(sorted((names or {}).items())),
        "connections": dict(sorted((connections or {}).items())),
        "ranges": {
            name: _range(store, series, now, span, step, hourly)
            for name, (span, step, hourly) in ranges.items()
        },
        "events": [e for e in events if e is not None],
        "timezone": timezone_info(now - longest, now),
        "notes": [{"ts": n.ts, "text": n.text} for n in store.notes(now - longest, now)],
        "settings_changes": _settings(store, now - longest, now),
        "findings": _findings(store, now - longest, now),
        "coverage": _coverage(store, now - longest, now),
        # The last 7 days against the 14 before for every series; empty with under 10
        # days of history (see analysis/trends.py).
        "trends": trend_rows(store, now, history=history),
        # What moved after each change (a Blue Iris update, a settings change, a note) in
        # the last CHANGES_DAYS, newest first; see analysis/changes.py.
        "changes": changes_report(store, now - horizon, now, history=history),
    }


def _range(store, series: list[Series], now: int, span: int, step: int, hourly: bool):
    """One range: every series as dense arrays on the range's own time grid."""
    end = now // step * step
    start = end - span
    count = span // step
    rows: dict[Series, list[Sample]] = {}
    # Hourly summaries exist only for finished hours; the newest hours come from the
    # per-minute samples, so the range does not end in an empty stretch.
    cutoff = start
    if hourly:
        done = store.sample_minutes(start, end, hourly=True)
        cutoff = done[-1] + HOUR if done else start
    # Summarised per step in SQLite: a week of minutes is about 800,000 rows otherwise.
    found = store.samples_grid(start, cutoff, step, hourly=True) if hourly else []
    found += store.samples_grid(cutoff, end, step)
    for smp in found:
        rows.setdefault(smp.series, []).append(smp)
    out = []
    for s in series:
        values, lo, hi, p95, n = _grid(rows.get(s, []), start, step, count)
        entry: dict[str, Any] = {
            "source": s.source, "subject": s.subject_key, "metric": s.metric, "unit": s.unit,
            "values": values,
        }  # fmt: skip
        if step > MINUTE or hourly:
            entry["min"], entry["max"] = lo, hi
        if any(v is not None for v in p95) and s.metric == "rtt_ms":
            entry["p95"] = p95
        if s.source == "bilog":
            entry["n"] = n  # AI checks, reconnect attempts: how many, not only the mean
        out.append(entry)
    days = span // DAY
    label = "24 hours" if span == DAY else f"{days} days"
    return {"label": label, "from": start, "to": end, "step": step, "points": count,
            "series": out}  # fmt: skip


def _grid(samples: list[Sample], start: int, step: int, count: int):
    """Samples on a grid of ``count`` steps: weighted mean, min, max, highest p95 and
    total count per step; None where there was no sample."""
    total = [0.0] * count
    weight = [0] * count
    lo: list[float | None] = [None] * count
    hi: list[float | None] = [None] * count
    p95: list[float | None] = [None] * count
    for s in samples:
        i = (s.ts - start) // step
        if not 0 <= i < count or s.value is None or not math.isfinite(s.value):
            continue
        w = max(int(s.n or 1), 1)
        total[i] += s.value * w
        weight[i] += w
        for arr, v, pick in ((lo, s.min, min), (hi, s.max, max), (p95, s.p95, max)):
            if v is not None and math.isfinite(v):
                arr[i] = v if arr[i] is None else pick(arr[i], v)
    values = [_round(total[i] / weight[i]) if weight[i] else None for i in range(count)]
    return values, [_round(v) for v in lo], [_round(v) for v in hi], \
        [_round(v) for v in p95], [w or None for w in weight]  # fmt: skip


def _round(v: float | None) -> float | int | None:
    """Four significant figures: enough for a chart, and a much smaller page."""
    if v is None:
        return None
    if v == 0:
        return 0
    r = round(v, 3 - int(math.floor(math.log10(abs(v)))))
    return int(r) if r == int(r) and abs(r) < 1e15 else r


def _event(e) -> dict[str, Any] | None:
    fields = EVENT_FIELDS.get(e.kind)
    if fields is None:
        return None
    data = {}
    for k in fields:
        v = (e.data or {}).get(k)
        if isinstance(v, str):
            v = v[:MAX_TEXT]
        elif not isinstance(v, (int, float, bool)) and v is not None:
            continue  # only plain values
        if v is not None:
            data[k] = v
    out: dict[str, Any] = {"ts": e.ts, "kind": e.kind, "subject": e.subject_key}
    if data:
        out["data"] = data
    return out


def _settings(store, since: int, until: int) -> list[dict[str, Any]]:
    """Which settings changed, by name only: never the values."""
    out = []
    for e in store.events(since=since, until=until):
        if e.source != "settings" or not e.kind.endswith("_changed"):
            continue
        changes = (e.data or {}).get("changes") or []
        paths = [str(c.get("path"))[:MAX_TEXT] for c in changes if isinstance(c, dict)]
        out.append({"ts": e.ts, "kind": e.kind, "paths": paths[:50]})
    return out


def _findings(store, since: int, until: int) -> list[dict[str, Any]]:
    """Each tracked finding with the stretches it was open in the period:
    [opened, resolved] pairs, with resolved None while it is still open."""
    tracked = {f.key: f for f in store.findings()}
    opened = store.events("finding_opened", since=since, until=until)
    resolved = store.events("finding_resolved", since=since, until=until)
    marks: dict[str, list[tuple[int, str]]] = {}
    for e in opened:
        marks.setdefault(e.subject_key, []).append((e.ts, "open"))
    for e in resolved:
        marks.setdefault(e.subject_key, []).append((e.ts, "resolved"))
    out = []
    for key, f in sorted(tracked.items()):
        spans: list[list[int | None]] = []
        current: int | None = None
        events = sorted(marks.get(key, []))
        if events and events[0][1] == "resolved":
            current = max(since, f.first_seen)  # open since before the period
        elif not events and f.state == "open":
            current = max(since, f.first_seen)
        for ts, what in events:
            if what == "open" and current is None:
                current = ts
            elif what == "resolved" and current is not None:
                spans.append([current, ts])
                current = None
        if current is not None:
            spans.append([current, None])
        if not spans:
            continue
        out.append({
            "key": key, "rule_id": f.rule_id, "subject": f.subject, "title": f.title,
            "severity": f.severity, "state": f.state, "muted": f.muted, "spans": spans,
            "held": f.held or None, "first_seen": f.first_seen, "last_seen": f.last_seen,
            "resolved_at": f.resolved_at, "times_opened": f.times_opened,
        })  # fmt: skip
    return out


def timezone_info(since: int, until: int) -> dict[str, Any]:
    """This PC's time zone over the period: its name and each UTC offset from the moment
    it starts, so the page shows this PC's local time even when opened on another PC, and
    a daylight-saving change in the period lands at the right moment."""
    changes: list[list[int]] = []
    step = 15 * MINUTE  # zones such as +5:45 or Lord Howe change on the quarter hour
    for ts in range(since // step * step, until + step, step):
        off = int(datetime.fromtimestamp(ts).astimezone().utcoffset().total_seconds())
        if not changes or changes[-1][1] != off:
            changes.append([ts, off])
    return {"name": datetime.fromtimestamp(until).astimezone().tzname(), "offsets": changes}


def _coverage(store, since: int, until: int) -> dict[str, Any]:
    """Where the monitor was not recording at all, and where one source was not seen
    while the monitor ran, as [from, to] stretches (UTC seconds)."""
    minutes = store.sample_minutes(since, until)
    # Per-minute samples are kept for the retention period (30 days by default); before
    # that, an hour with a summary counts as recorded for its whole hour.
    oldest = minutes[0] if minutes else until
    older = [h + m * MINUTE for h in store.sample_minutes(since, oldest, hourly=True)
             for m in range(60) if h + m * MINUTE < oldest]  # fmt: skip
    running = sorted(set(older) | set(minutes))
    out: dict[str, Any] = {
        "first_sample": running[0] if running else None,
        "monitor_gaps": _gaps(running, since, until),
        "source_gaps": {},
    }
    present = set(minutes)
    for source in GAP_SOURCES:
        own = store.sample_minutes(since, until, source)
        # Count only gaps while the monitor ran: minutes it recorded something else.
        missing = sorted(present - set(own))
        out["source_gaps"][source] = _runs(missing)
    return out


def _gaps(minutes: list[int], since: int, until: int) -> list[list[int]]:
    """Stretches of GAP_MINUTES or more without a sample, within [since, until)."""
    gaps = []
    prev = minutes[0] if minutes else until
    if minutes and minutes[0] - since >= GAP_MINUTES * MINUTE:
        gaps.append([since, minutes[0]])
    for ts in minutes[1:]:
        if ts - prev > GAP_MINUTES * MINUTE:
            gaps.append([prev + MINUTE, ts])
        prev = ts
    if minutes and until - (minutes[-1] + MINUTE) >= GAP_MINUTES * MINUTE:
        gaps.append([minutes[-1] + MINUTE, until])
    return gaps


def _runs(minutes: list[int]) -> list[list[int]]:
    """Consecutive missing minutes as [from, to] stretches, GAP_MINUTES or longer."""
    out: list[list[int]] = []
    for ts in minutes:
        if out and ts == out[-1][1]:
            out[-1][1] = ts + MINUTE
        else:
            out.append([ts, ts + MINUTE])
    return [r for r in out if r[1] - r[0] >= GAP_MINUTES * MINUTE]
