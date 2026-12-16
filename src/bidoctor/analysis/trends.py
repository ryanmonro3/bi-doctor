"""Trends over days and weeks, from the monitor's hourly summaries (0.6).

Plain statistics that can be told in a finding's evidence:

* a value per day (the median of its hours, or a count);
* the last 7 days against the 14 before (medians of the daily values);
* how many of the last 7 days were above (or below) the median of the 14 before, so a
  change that held is told from one bad day;
* the slope (Theil-Sen: the median of the slopes between every two days, so one odd day
  does not tilt it) and how steady it is: the share of day pairs that moved the same
  way as the slope (1.0: every later day higher than every earlier one). On the test PC
  day-to-day values (pings, frame rates) are noisy: about 0.5-0.75 with no real change.

Nothing here decides what is a problem; the TRD- checks do (rules/trends.py).
"""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import date, datetime, timedelta, tzinfo
from statistics import median

RECENT_DAYS = 7
BASE_DAYS = 14
MIN_DAYS = 10  # days with data before a trend is judged
MIN_RECENT = 4  # ...of which at least this many in the last 7
MIN_BASE = 3  # ...and this many in the 14 before


def by_day(
    rows: Iterable[tuple[float, float]],
    tz: tzinfo | None = None,
    agg: Callable[[list[float]], float] = median,
) -> dict[date, float]:
    """(UTC seconds, value) rows to one value per local day."""
    days: dict[date, list[float]] = defaultdict(list)
    for ts, v in rows:
        if v is not None:
            days[datetime.fromtimestamp(ts, tz).date()].append(v)
    return {d: agg(vs) for d, vs in days.items()}


def theil_sen(points: list[tuple[float, float]]) -> float | None:
    """Median slope between every two points (x, y); None with fewer than 2 x values."""
    slopes = [
        (y2 - y1) / (x2 - x1)
        for i, (x1, y1) in enumerate(points)
        for x2, y2 in points[i + 1 :]
        if x2 != x1
    ]
    return median(slopes) if slopes else None


def steadiness(points: list[tuple[float, float]], slope: float) -> float:
    """Share of point pairs (ties left out) that moved in the slope's direction."""
    same = other = 0
    for i, (x1, y1) in enumerate(points):
        for x2, y2 in points[i + 1 :]:
            if x2 == x1 or y2 == y1:
                continue
            if ((y2 - y1) / (x2 - x1) > 0) == (slope > 0):
                same += 1
            else:
                other += 1
    return same / (same + other) if same + other else 0.0


@dataclass(frozen=True)
class Trend:
    days: int  # days with data in the 21-day window
    recent: float  # median of the last 7 days' values
    base: float  # median of the 14 days before
    per_week: float  # slope, per 7 days
    steady: float  # 0..1, see steadiness()
    last_day: date
    above: int = 0  # of the last 7 days' values, how many above the base median
    below: int = 0  # ...and below it
    recent_n: int = 0  # how many of the last 7 days have data

    @property
    def change(self) -> float:
        return self.recent - self.base

    @property
    def ratio(self) -> float | None:
        return self.recent / self.base if self.base else None


def compare(daily: dict[date, float], end: date | None = None) -> Trend | None:
    """The last 7 days against the 14 before, or None with too little data."""
    if not daily:
        return None
    last = end or max(daily)
    split, start = (
        last - timedelta(days=RECENT_DAYS),
        last - timedelta(days=RECENT_DAYS + BASE_DAYS),
    )
    recent = [v for d, v in daily.items() if split < d <= last]
    base = [v for d, v in daily.items() if start < d <= split]
    if len(recent) + len(base) < MIN_DAYS or len(recent) < MIN_RECENT or len(base) < MIN_BASE:
        return None
    pts = sorted((d.toordinal(), v) for d, v in daily.items() if start < d <= last)
    slope = theil_sen(pts) or 0.0
    base_mid = median(base)
    return Trend(
        days=len(pts),
        recent=median(recent),
        base=base_mid,
        per_week=slope * 7,
        steady=steadiness(pts, slope) if slope else 0.0,
        last_day=last,
        above=sum(1 for v in recent if v > base_mid),
        below=sum(1 for v in recent if v < base_mid),
        recent_n=len(recent),
    )


@dataclass(frozen=True)
class Climb:
    """A value that keeps climbing within one run of a program (a leak)."""

    since: float  # UTC seconds: the start of the run (or of the data)
    hours: float
    start_value: float
    now_value: float
    per_day: float
    steady: float


def climb(rows: list[tuple[float, float]], since: float, min_days: float = 3.0) -> Climb | None:
    """Hourly (UTC seconds, value) rows from ``since`` on: the slope per day and how
    steady it is, judged on 6-hour medians (so a busy evening does not count as a climb).
    None with less than ``min_days`` of data."""
    rows = sorted((t, v) for t, v in rows if t >= since and v is not None)
    if not rows or rows[-1][0] - rows[0][0] < min_days * 86400:
        return None
    blocks: dict[int, list[float]] = defaultdict(list)
    for t, v in rows:
        blocks[int(t // 21600)].append(v)
    pts = [(k * 0.25, median(vs)) for k, vs in sorted(blocks.items())]  # x in days
    slope = theil_sen(pts) or 0.0
    return Climb(
        since=rows[0][0],
        hours=(rows[-1][0] - rows[0][0]) / 3600,
        start_value=pts[0][1],
        now_value=pts[-1][1],
        per_day=slope,
        steady=steadiness(pts, slope) if slope else 0.0,
    )


# --- the same comparison for every series: the dashboard's and the daily report's table ---

DAY = 86400
SPAN = (RECENT_DAYS + BASE_DAYS + 1) * DAY  # the window the day-by-day comparisons read
MIN_RATIO = 1.15  # a change under 15% is "the same", whatever its size
MIN_DAYS_ON_SIDE = 5  # of the last 7 days on the same side of the earlier median


def stream_loss_days(
    store, since: int, until: int, tz: tzinfo | None = None
) -> dict[str, dict[date, float]]:
    """Stream losses per camera per local day, with 0 on the days the monitor recorded
    (its pings) and no loss was logged: a day with no data is not a day without losses."""
    hours = store.sample_minutes(since, until + 60, source="ping", hourly=True)
    covered = {datetime.fromtimestamp(t, tz).date() for t in hours}
    counts: dict[str, Counter[date]] = {}
    for e in store.events("stream_loss", since=since, until=until + 60):
        counts.setdefault(e.subject_key, Counter())[datetime.fromtimestamp(e.ts, tz).date()] += 1
    return {
        key: {d: float(c.get(d, 0)) for d in covered} for key, c in counts.items()
    }  # fmt: skip


@dataclass(frozen=True)
class Spec:
    source: str
    metric: str
    prefix: str  # subject keys that start with this
    label: str
    unit: str
    worse: str  # "up", "down", or "" when neither direction is bad
    min_change: float  # in the unit: smaller changes are "the same"
    scale: float = 1.0  # the unit shown, from the stored one
    p95: bool = False  # the hourly 95th percentile instead of the mean
    mean: bool = False  # the mean of the hours in a day instead of their median


SPECS = (
    Spec("ping", "rtt_ms", "camera:", "Ping time (95th percentile)", "ms", "up", 5, p95=True),
    Spec("ping", "rtt_ms", "device:", "Ping time (95th percentile)", "ms", "up", 5, p95=True),
    Spec("ping", "loss_pct", "camera:", "Packet loss", "%", "up", 1, mean=True),
    Spec("ping", "loss_pct", "device:", "Packet loss", "%", "up", 1, mean=True),
    Spec("api", "fps", "camera:", "Frame rate", "fps", "down", 1),
    Spec("api", "bps", "camera:", "Main stream bitrate", "Mbit/s", "", 0.2, scale=8e-6),
    Spec("bilog", "ai_ms", "camera:", "AI check time", "ms", "up", 100),
    Spec("perf", "private_mb", "process:", "Blue Iris memory", "MB", "up", 100),
    Spec("perf", "handles", "process:", "Blue Iris handles", "", "up", 100),
    Spec("perf", "cpu_pct", "process:", "Blue Iris CPU", "%", "up", 3),
    Spec("perf", "commit_pct", "system:", "Committed memory", "%", "up", 2),
)
LOSS_SPEC = Spec("events", "stream_loss", "camera:", "Stream losses a day", "", "up", 2)


def _row(spec: Spec, subject: str, t: Trend) -> dict:
    recent, base = t.recent * spec.scale, t.base * spec.scale
    change = recent - base
    big = abs(change) >= spec.min_change and (
        (base == 0 and recent != 0) or (base != 0 and not 1 / MIN_RATIO < recent / base < MIN_RATIO)
    )
    held = t.above if change > 0 else t.below
    direction = "up" if change > 0 else "down"
    if not big or held < MIN_DAYS_ON_SIDE:
        direction = "flat"
    verdict = "same"
    if direction != "flat":
        verdict = (
            "changed" if not spec.worse else ("worse" if direction == spec.worse else "better")
        )
    return {
        "subject": subject,
        "metric": spec.metric,
        "label": spec.label,
        "unit": spec.unit,
        "recent": round(recent, 2),
        "base": round(base, 2),
        "change_pct": round(100 * change / base) if base else None,
        "per_week": round(t.per_week * spec.scale, 2),
        "direction": direction,
        "verdict": verdict,
        "days_held": held if direction != "flat" else 0,
        "days": t.recent_n,
    }


def trend_rows(
    store, end: int | None = None, tz: tzinfo | None = None, min_history_days: float = MIN_DAYS
) -> list[dict]:
    """Every series' last 7 days against the 14 before (one row each, ``direction`` up,
    down or flat; ``verdict`` worse, better, changed or same), for the dashboard and the
    daily report. Empty with less than ``min_history_days`` of history. Reads the store
    only."""
    latest = store.latest_sample_ts()
    first = store.first_hourly_ts()
    if not latest or not first:
        return []
    end = min(end, latest) if end else latest
    if end - first < min_history_days * DAY:
        return []
    since = end - SPAN
    last_day = datetime.fromtimestamp(end - 1, tz).date()
    rows: list[dict] = []
    for spec in SPECS:
        found: dict[str, list[tuple[float, float]]] = defaultdict(list)
        for s in store.samples(spec.metric, None, since, end, hourly=True, source=spec.source):
            if s.series.subject_key.startswith(spec.prefix) and s.value is not None:
                v = s.p95 if spec.p95 and s.p95 is not None else s.value
                found[s.series.subject_key].append((s.ts, v))
        for subject, pts in sorted(found.items()):
            agg = (lambda v: sum(v) / len(v)) if spec.mean else median
            t = compare(by_day(pts, tz, agg), last_day)
            if t is not None:
                rows.append(_row(spec, subject, t))
    for subject, days in sorted(stream_loss_days(store, since, end, tz).items()):
        if subject.startswith(LOSS_SPEC.prefix):
            t = compare(days, last_day)
            if t is not None:
                rows.append(_row(LOSS_SPEC, subject, t))
    return rows
