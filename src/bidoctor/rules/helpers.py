"""Shared helpers for rule modules."""

from __future__ import annotations

from datetime import datetime, timedelta

from bidoctor.analysis.logsummary import CameraSignal
from bidoctor.core import timefmt
from bidoctor.rules.engine import Context

WINDOW_DAYS = 30
# NET-001 reports a camera from this many stream losses a day; other rules refer to it.
FREQUENT_LOSSES_PER_DAY = 5


def recent_losses(ctx: Context, sig: CameraSignal, days: int = WINDOW_DAYS) -> list[datetime]:
    """Stream losses within the last ``days`` of the log (local naive times)."""
    if not ctx.logs or not ctx.logs.last:
        return []
    start = ctx.logs.last - timedelta(days=days)
    return [t for t in sig.losses if t >= start]


def recent_items(ctx: Context, items, days: int = WINDOW_DAYS) -> list:
    """Log items (anything with a local ``time``) within the last ``days`` of the log,
    oldest first."""
    if not ctx.logs or not ctx.logs.last:
        return []
    start = ctx.logs.last - timedelta(days=days)
    return sorted((i for i in items if i.time >= start), key=lambda i: i.time)


def count_by(items, labels: dict[str, str]) -> list[str]:
    """Evidence lines "Label: N", most frequent first, for items with a ``kind``."""
    counts: dict[str, int] = {}
    for i in items:
        counts[i.kind] = counts.get(i.kind, 0) + 1
    return [f"{labels.get(k, k)}: {n}" for k, n in sorted(counts.items(), key=lambda kv: -kv[1])]


def plural(n: int, noun: str) -> str:
    """ "1 error", "2 errors"."""
    return f"{n} {noun}" if n == 1 else f"{n} {noun}s"


def span_line(items) -> str:
    first, last = items[0].time, items[-1].time
    if first == last:
        return f"Seen once, {timefmt.stamp(first)} (Blue Iris log time)"
    return f"First {timefmt.stamp(first)}, last {timefmt.stamp(last)} (Blue Iris log time)"


def pc_time(ctx: Context, t: datetime) -> str:
    """A UTC time (crashes, Windows events) as this PC's local time, for evidence lines."""
    return timefmt.stamp(t.astimezone(ctx.tz) if ctx.tz else t.astimezone())


def window_days(ctx: Context, days: int = WINDOW_DAYS) -> float:
    """Length of the analysed window: the log span, capped at ``days``."""
    if not ctx.logs:
        return 0.0
    return min(float(days), ctx.logs.days)


def per_day(n: int, days: float) -> float:
    return n / days if days > 0 else 0.0


def fmt_rate(n: int, days: float) -> str:
    rate = per_day(n, days)
    when = f"{days:.0f} days" if days >= 2 else f"{days * 24:.0f} hours"
    return f"{n} in the last {when} ({rate:.1f} per day)"


def drive_of(path: str | None) -> str | None:
    if not path or len(path) < 2 or path[1] != ":":
        return None
    return path[0].upper() + ":"


LIST_SECTIONS = {
    "firewall_rules",
    "firewall_profiles",
    "network_profiles",
    "listening",
    "volumes",
    "physical_disks",
    "adapters",
    "gpus",
    "system_events",
}


def sysinfo_section(ctx: Context, name: str):
    """A sysinfo section in the expected shape, or None.

    Missing, failed (``{"error": ...}``) and wrongly shaped sections all give None, so
    rules never crash on odd data from an unusual Windows install. List sections only
    keep their dict items.
    """
    v = ctx.sysinfo.get(name) if isinstance(ctx.sysinfo, dict) else None
    if isinstance(v, dict) and "error" in v:
        return None
    if name in LIST_SECTIONS:
        if not isinstance(v, list):
            return None
        return [item for item in v if isinstance(item, dict)]
    return v if isinstance(v, dict) else None
