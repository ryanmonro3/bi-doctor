"""Before and after a change (0.6): what moved in the days after a Blue Iris update, a
settings change, a note or a time the user picks, against the same number of days before.

A change point comes from what the monitor recorded: a different Blue Iris version at a
start, a changed Blue Iris or Windows setting (the setting's name, never its value), a
note on the timeline. Changes within CHANGE_MERGE_S of each other are one point (an
update also changes the version setting and restarts Blue Iris).

The window is the same length on both sides, whole days (at most 7), so each side has
the same hours of the day. It is as long as the data allows: with a change 4 days after
the monitor started, 4 days. Under 2 days is "too soon to say". A series counts as
moved on the same rules as the trend table (analysis/trends.py): at least 15% and a set
size, and held on 70% of the days after.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, tzinfo
from math import ceil
from statistics import median

from bidoctor.analysis.precursors import unplanned_crashes
from bidoctor.analysis.trends import (
    DAY,
    LOSS_SPEC,
    SPECS,
    History,
    Spec,
    Trend,
    load_history,
    to_row,
)

MAX_WINDOW_DAYS = 7
MIN_WINDOW_DAYS = 2
MIN_BLOCK_HOURS = 12  # hours with data for a day-block to count
CHANGE_MERGE_S = 2 * 3600
# Windows settings (sysinfo sections) that change by themselves: not a change of the user's.
NOISY_WINDOWS = ("gpus", "os/", "adapters", "volumes", "physical_disks", "system_events")
LABEL_MAX = 80


@dataclass
class Change:
    ts: int
    kinds: list[str]  # "update", "settings", "windows", "note"
    label: str
    to_version: str | None = None  # the new Blue Iris version, for an update


def _paths(data: dict) -> list[str]:
    ch = data.get("changes") or data.get("paths") or []
    out = []
    for c in ch:
        p = c.get("path") if isinstance(c, dict) else c
        if isinstance(p, str):
            out.append(p)
    return out


def change_points(store, since: int, until: int) -> list[Change]:
    """The changes in [since, until], oldest first. Reads the store only."""
    found: list[Change] = []
    last_version = None
    # Every start, also one after a crash: the version before ``since`` matters.
    starts = sorted(
        store.events("bi_started") + store.events("bi_restarted_after_crash"), key=lambda e: e.ts
    )
    for e in starts:
        v = (e.data or {}).get("version")
        if isinstance(v, str) and v:
            if last_version and v != last_version and since <= e.ts <= until:
                found.append(Change(e.ts, ["update"], f"Blue Iris {last_version} to {v}", v))
            last_version = v
    for e in store.events("settings_changed", since=since, until=until + 1):
        names = [p for p in _paths(e.data or {}) if p != "version"]  # the update has it
        if names:
            found.append(
                Change(e.ts, ["settings"], "Blue Iris settings changed: " + ", ".join(names[:3]))
            )
    for e in store.events("sysinfo_changed", since=since, until=until + 1):
        names = [p for p in _paths(e.data or {}) if not p.startswith(NOISY_WINDOWS)]
        if names:
            found.append(
                Change(e.ts, ["windows"], "Windows settings changed: " + ", ".join(names[:3]))
            )
    for n in store.notes(since, until + 1):
        found.append(Change(n.ts, ["note"], "Note: " + n.text.strip().replace("\n", " ")))
    found.sort(key=lambda c: c.ts)
    merged: list[Change] = []
    for c in found:
        if merged and c.ts - merged[-1].ts <= CHANGE_MERGE_S:
            m = merged[-1]
            m.kinds += [k for k in c.kinds if k not in m.kinds]
            m.label += "; " + c.label
            m.to_version = m.to_version or c.to_version
        else:
            merged.append(Change(c.ts, list(c.kinds), c.label, c.to_version))
    for m in merged:
        if len(m.label) > LABEL_MAX:
            m.label = m.label[: LABEL_MAX - 1].rstrip() + "…"
    return merged


def window_days(ts: int, first: int, end: int) -> int:
    """Whole days on each side of ``ts``: as many as both sides have, at most 7."""
    return int(min(MAX_WINDOW_DAYS, (end - ts) // DAY, (ts - first) // DAY))


def _blocks(
    points, ts: int, days: int, agg, min_hours: int = MIN_BLOCK_HOURS
) -> tuple[list[float], list[float]]:
    """Daily values before and after ``ts`` (24-hour blocks counted from it), leaving out
    blocks with under ``min_hours`` hourly rows."""
    by: dict[int, list[float]] = {}
    for t, v in points:
        k = (t - ts) // DAY
        if -days <= k < days:
            by.setdefault(k, []).append(v)
    full = {k: agg(vs) for k, vs in by.items() if len(vs) >= min_hours}
    return [v for k, v in sorted(full.items()) if k < 0], [
        v for k, v in sorted(full.items()) if k >= 0
    ]


def _trend(before: list[float], after: list[float]) -> tuple[Trend, int]:
    base = median(before)
    t = Trend(
        days=len(before) + len(after),
        recent=median(after),
        base=base,
        per_week=0.0,
        steady=0.0,
        last_day=datetime.fromtimestamp(0).date(),
        above=sum(1 for v in after if v > base),
        below=sum(1 for v in after if v < base),
        recent_n=len(after),
    )
    return t, max(2, ceil(0.7 * len(after)))


def compare_at(history: History, ts: int, first: int, end: int, crashes: list[int]) -> dict:
    """What moved after ``ts``. ``first``: when the data starts; ``end``: where it ends;
    ``crashes``: crash times. Rows are those that moved (worse first), see trends.trend_rows
    for their fields; ``same`` counts the series that did not."""
    days = window_days(ts, first, end)
    out = {
        "ts": ts,
        "window_days": days,
        "rows": [],
        "same": 0,
        "crashes_before": 0,
        "crashes_after": 0,
    }
    if days < MIN_WINDOW_DAYS:
        return out
    lo, hi = ts - days * DAY, ts + days * DAY
    out["crashes_before"] = sum(1 for c in crashes if lo <= c < ts)
    out["crashes_after"] = sum(1 for c in crashes if ts <= c < hi)
    rows = []

    def add(spec: Spec, subject: str, before: list[float], after: list[float]) -> None:
        if len(before) < MIN_WINDOW_DAYS or len(after) < MIN_WINDOW_DAYS:
            return
        t, need = _trend(before, after)
        row = to_row(spec, subject, t, need)
        row["days"] = len(after)
        rows.append(row)

    for (i, subject), pts in history.series.items():
        spec = SPECS[i]
        agg = (lambda v: sum(v) / len(v)) if spec.mean else median
        before, after = _blocks(
            [(t, v) for t, v in pts if lo <= t < hi], ts, days, agg, spec.min_hours
        )
        add(spec, subject, before, after)
    hours = [t for t in history.ping_hours if lo <= t < hi]
    for subject, times in history.losses.items():
        if not subject.startswith(LOSS_SPEC.prefix):
            continue
        before, after = [], []
        for k in range(-days, days):
            block = [t for t in hours if (t - ts) // DAY == k]
            if len(block) < MIN_BLOCK_HOURS:
                continue
            n = float(sum(1 for t in times if (t - ts) // DAY == k))
            (before if k < 0 else after).append(n)
        add(LOSS_SPEC, subject, before, after)
    order = {"worse": 0, "changed": 1, "better": 2}
    moved = [r for r in rows if r["verdict"] != "same"]

    def size(r: dict) -> int:  # a new value (it was zero before) counts as the biggest
        return 10**6 if r["change_pct"] is None else abs(r["change_pct"])

    moved.sort(key=lambda r: (order[r["verdict"]], -size(r), r["subject"]))
    out["rows"] = moved
    out["same"] = len(rows) - len(moved)
    return out


def changes_report(
    store,
    since: int,
    until: int,
    tz: tzinfo | None = None,
    limit: int = 12,
    history: History | None = None,
) -> list[dict]:
    """The change points in [since, until] (newest first, at most ``limit``), each with
    what moved after it. ``history`` must cover from ``since`` less 7 days to ``until``."""
    first = store.first_hourly_ts()
    latest = store.latest_sample_ts()
    if not first or not latest:
        return []
    end = min(until, latest)
    points = change_points(store, since, end)[-limit:]
    if not points:
        return []
    h = history or load_history(store, since - MAX_WINDOW_DAYS * DAY, end)
    crashes = unplanned_crashes(store, since - MAX_WINDOW_DAYS * DAY, end + 1)
    out = []
    for c in reversed(points):
        r = compare_at(h, c.ts, first, end, crashes)
        r.update(kinds=c.kinds, label=c.label, version=c.to_version)
        out.append(r)
    return out


def describe(row: dict, name: str) -> str:
    """One line for a moved series: "Pool Cam, stream losses a day: 21 to 31 (+44%)"."""
    unit = f" {row['unit']}" if row.get("unit") else ""
    pct = "new" if row.get("change_pct") is None else f"{row['change_pct']:+d}%"
    return f"{name}, {row['label'].lower()}: {row['base']:g} to {row['recent']:g}{unit} ({pct})"
