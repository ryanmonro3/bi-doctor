"""Per-minute summaries of high-rate measurements, made in memory before storing.

A ping every second gives 60 values a minute per device; only their count, mean,
minimum, maximum and 95th percentile are stored (docs/design/0.2-monitor.md, D2).
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field


@dataclass(frozen=True, slots=True)
class Series:
    """What is measured. ``subject_key`` uses the stable keys findings use."""

    source: str  # collector, e.g. "ping"
    subject_key: str  # e.g. "camera:pool", "device:router", "process:blueiris"
    metric: str  # e.g. "rtt_ms", "loss_pct", "fps"
    unit: str = ""


@dataclass(frozen=True, slots=True)
class Sample:
    """One series summarised over one interval starting at ``ts`` (UTC seconds)."""

    series: Series
    ts: int
    n: int
    value: float | None  # mean
    min: float | None = None
    max: float | None = None
    p95: float | None = None


def percentile(values: list[float], p: float) -> float | None:
    """Nearest-rank percentile (the smallest value with at least p% at or below it)."""
    if not values:
        return None
    s = sorted(values)
    return s[min(len(s), max(1, math.ceil(p / 100 * len(s)))) - 1]


def summarize(series: Series, ts: int, values: list[float]) -> Sample:
    if not values:
        return Sample(series, ts, 0, None)
    return Sample(
        series,
        ts,
        len(values),
        sum(values) / len(values),
        min(values),
        max(values),
        percentile(values, 95),
    )


@dataclass
class MinuteSummarizer:
    """Collects values per series and minute; ``flush`` returns finished minutes.

    A minute is finished once ``now`` has passed its end. Values that arrive for a
    minute already flushed (a late reading) start a new bucket for that minute,
    which the store then replaces; nothing is lost silently.
    """

    _buckets: dict[tuple[Series, int], list[float]] = field(default_factory=dict)

    def add(self, series: Series, ts: float, value: float) -> None:
        minute = int(ts) // 60 * 60
        self._buckets.setdefault((series, minute), []).append(float(value))

    def flush(self, now: float, *, everything: bool = False) -> list[Sample]:
        """Samples for every minute that ended at or before ``now`` (or all, at shutdown)."""
        done = [k for k in self._buckets if everything or k[1] + 60 <= now]
        out = [
            summarize(series, minute, self._buckets.pop((series, minute)))
            for series, minute in done
        ]
        return sorted(
            out, key=lambda s: (s.ts, s.series.source, s.series.subject_key, s.series.metric)
        )

    def __len__(self) -> int:
        return len(self._buckets)
