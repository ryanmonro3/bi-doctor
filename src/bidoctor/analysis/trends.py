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


def load_losses(store, since: int, until: int) -> tuple[list[int], dict[str, list[int]]]:
    """The hours the monitor recorded pings (UTC seconds) and each camera's stream loss
    times, in [since, until]."""
    hours = store.sample_minutes(since, until + 60, source="ping", hourly=True)
    losses: dict[str, list[int]] = defaultdict(list)
    for e in store.events("stream_loss", since=since, until=until + 60):
        losses[e.subject_key].append(e.ts)
    return hours, dict(losses)


MIN_DAY_HOURS = 12  # ping hours a day needs to count as recorded


def loss_days(
    hours: Iterable[int],
    losses: dict[str, list[int]],
    tz: tzinfo | None = None,
    exclude: date | None = None,
) -> dict[str, dict[date, float]]:
    """Stream losses per camera per local day, with 0 on the days the monitor recorded
    (at least MIN_DAY_HOURS of pings) and no loss was logged: a day with little or no
    data is not a day without losses. ``exclude``: the day in progress, whose count is
    still growing."""
    per_day = Counter(datetime.fromtimestamp(t, tz).date() for t in hours)
    covered = {d for d, n in per_day.items() if n >= MIN_DAY_HOURS and d != exclude}
    out: dict[str, dict[date, float]] = {}
    for key, times in losses.items():
        c = Counter(datetime.fromtimestamp(t, tz).date() for t in times)
        out[key] = {d: float(c.get(d, 0)) for d in covered}
    return out


def stream_loss_days(
    store, since: int, until: int, tz: tzinfo | None = None, exclude: date | None = None
) -> dict[str, dict[date, float]]:
    return loss_days(*load_losses(store, since, until), tz, exclude)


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
    min_hours: int = 12  # hourly rows a 24-hour block needs in a before/after comparison


SPECS = (
    Spec("ping", "rtt_ms", "camera:", "Ping time (95th percentile)", "ms", "up", 5, p95=True),
    Spec("ping", "rtt_ms", "device:", "Ping time (95th percentile)", "ms", "up", 5, p95=True),
    Spec("ping", "loss_pct", "camera:", "Packet loss", "%", "up", 1, mean=True),
    Spec("ping", "loss_pct", "device:", "Packet loss", "%", "up", 1, mean=True),
    Spec("api", "fps", "camera:", "Frame rate", "fps", "down", 1),
    Spec("api", "bps", "camera:", "Main stream bitrate", "Mbit/s", "", 0.2, scale=8e-6),
    Spec("bilog", "ai_ms", "camera:", "AI check time", "ms", "up", 100, min_hours=4),
    Spec("perf", "private_mb", "process:", "Blue Iris memory", "MB", "up", 100),
    Spec("perf", "handles", "process:", "Blue Iris handles", "", "up", 100),
    Spec("perf", "cpu_pct", "process:", "Blue Iris CPU", "%", "up", 3),
    Spec("perf", "commit_pct", "system:", "Committed memory", "%", "up", 2),
)
LOSS_SPEC = Spec("events", "stream_loss", "camera:", "Stream losses a day", "", "up", 2)


@dataclass
class History:
    """The hourly summaries and loss events of [since, until], read once: the trend table
    and the before/after comparisons slice it instead of asking the store again."""

    since: int
    until: int
    series: dict[tuple[int, str], list[tuple[int, float]]]  # (index in SPECS, subject)
    ping_hours: list[int]
    losses: dict[str, list[int]]


def load_history(store, since: int, until: int) -> History:
    series: dict[tuple[int, str], list[tuple[int, float]]] = {}
    for i, spec in enumerate(SPECS):
        for s in store.samples(spec.metric, None, since, until, hourly=True, source=spec.source):
            if s.series.subject_key.startswith(spec.prefix) and s.value is not None:
                v = s.p95 if spec.p95 and s.p95 is not None else s.value
                series.setdefault((i, s.series.subject_key), []).append((s.ts, v))
    hours, losses = load_losses(store, since, until)
    return History(since, until, series, hours, losses)


def to_row(spec: Spec, subject: str, t: Trend, need: int = MIN_DAYS_ON_SIDE) -> dict:
    recent, base = t.recent * spec.scale, t.base * spec.scale
    change = recent - base
    big = abs(change) >= spec.min_change and (
        (base == 0 and recent != 0) or (base != 0 and not 1 / MIN_RATIO < recent / base < MIN_RATIO)
    )
    held = t.above if change > 0 else t.below
    direction = "up" if change > 0 else "down"
    if not big or held < need:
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
    store,
    end: int | None = None,
    tz: tzinfo | None = None,
    min_history_days: float = MIN_DAYS,
    history: History | None = None,
) -> list[dict]:
    """Every series' last 7 days against the 14 before (one row each, ``direction`` up,
    down or flat; ``verdict`` worse, better, changed or same), for the dashboard and the
    daily report. Empty with less than ``min_history_days`` of history. ``history``: an
    already loaded History to slice (it must cover the last 22 days)."""
    latest = store.latest_sample_ts()
    first = store.first_hourly_ts()
    if not latest or not first:
        return []
    end = min(end, latest) if end else latest
    if end - first < min_history_days * DAY:
        return []
    since = end - SPAN
    last_day = datetime.fromtimestamp(end - 1, tz).date()
    h = history or load_history(store, since, end)
    rows: list[dict] = []
    for (i, subject), pts in sorted(h.series.items(), key=lambda kv: (kv[0][0], kv[0][1])):
        spec = SPECS[i]
        pts = [(t, v) for t, v in pts if since <= t < end]
        agg = (lambda v: sum(v) / len(v)) if spec.mean else median
        t = compare(by_day(pts, tz, agg), last_day)
        if t is not None:
            rows.append(to_row(spec, subject, t))
    window = [t for t in h.ping_hours if since <= t <= end]
    cut = {k: [t for t in v if since <= t <= end] for k, v in h.losses.items()}
    # The day in progress is left out of the counts, so the 7 days end the day before.
    for subject, days in sorted(loss_days(window, cut, tz, last_day).items()):
        if subject.startswith(LOSS_SPEC.prefix):
            t = compare(days, last_day - timedelta(days=1))
            if t is not None:
                rows.append(to_row(LOSS_SPEC, subject, t))
    return rows
