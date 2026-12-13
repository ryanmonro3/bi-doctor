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

from collections import defaultdict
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
