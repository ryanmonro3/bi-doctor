"""Trends (0.6): analysis/trends.py and the TRD- checks, on synthetic monitor stores."""

from datetime import date, timedelta

import pytest

from bidoctor.analysis.trends import (
    by_day,
    climb,
    compare,
    steadiness,
    theil_sen,
    trend_rows,
)
from bidoctor.monitor.store import DAY, Event, Store
from bidoctor.monitor.summary import Sample, Series
from bidoctor.rules.coverage import unevaluated
from bidoctor.rules.engine import Context
from test_checks_05 import NOW
from test_rules import bi_with, camera, run

HOUR = 3600


@pytest.fixture
def st(tmp_path):
    with Store(tmp_path / "monitor.db", free_bytes=lambda: 10 << 30) as s:
        yield s


def hourly(st, source, key, metric, value_at, days=21, p95=None, roll=True):
    """One sample an hour for ``days`` up to NOW, value_at(hours_ago) -> value; rolled up
    into the hourly table as the monitor does (the roll-up is incremental: with several
    series, roll once, after the last)."""
    s = Series(source, key, metric, "")
    rows = []
    for h in range(days * 24, 0, -1):
        v = value_at(h)
        rows.append(Sample(s, NOW - h * HOUR, 60, v, v, v, p95(h) if p95 else v))
    st.write(rows, [])
    if roll:
        st.rollup(now=NOW + HOUR)


def ctx(st, **kw):
    from datetime import datetime

    c = Context(store=st, **kw)
    c.now = datetime.fromtimestamp(NOW)
    return c


# --- the statistics ---------------------------------------------------------------------


def test_theil_sen_ignores_one_odd_day_and_steadiness_counts_pairs():
    pts = [(x, 10.0 + x) for x in range(10)]
    pts[4] = (4, 500.0)  # one bad day
    assert theil_sen(pts) == pytest.approx(1.0)
    assert steadiness([(0, 1), (1, 2), (2, 3)], 1.0) == 1.0
    assert steadiness([(0, 1), (1, 3), (2, 2)], 1.0) == pytest.approx(2 / 3)
    assert theil_sen([(1, 1)]) is None


def test_compare_needs_enough_days_and_counts_the_days_above():
    d0 = date(2026, 12, 1)
    flat = {d0 + timedelta(days=i): 10.0 for i in range(21)}
    t = compare(flat)
    assert (t.recent, t.base, t.above, t.below, t.recent_n) == (10.0, 10.0, 0, 0, 7)
    step = {**flat, **{d0 + timedelta(days=i): 20.0 for i in range(15, 21)}}
    t = compare(step)
    assert t.recent == 20.0 and t.base == 10.0 and t.above == 6 and t.ratio == 2.0
    assert compare({d0 + timedelta(days=i): 1.0 for i in range(9)}) is None  # 9 days
    old = {d0 + timedelta(days=i): 1.0 for i in range(14)}
    assert compare(old, end=d0 + timedelta(days=21)) is None  # nothing in the last 7 days


def test_by_day_uses_local_days():
    from datetime import UTC, datetime, timezone

    t = datetime(2026, 12, 1, 23, 30, tzinfo=UTC).timestamp()
    assert list(by_day([(t, 1.0)], timezone(timedelta(hours=-5)))) == [date(2026, 12, 1)]
    assert list(by_day([(t, 1.0)], timezone(timedelta(hours=2)))) == [date(2026, 12, 2)]


def test_climb_on_6_hour_medians():
    rows = [(h * HOUR, 3000.0 + 100 * h / 24 + (300 if h % 24 == 20 else 0)) for h in range(300)]
    c = climb(rows, 0)
    assert c.per_day == pytest.approx(100, rel=0.05) and c.steady > 0.9
    assert climb(rows[:48], 0) is None  # 2 days: too short


# --- TRD-001 ----------------------------------------------------------------------------


def memory(st, per_day, days=12, base=3400.0):
    hourly(st, "perf", "process:blueiris", "private_mb",
           lambda h: base + per_day * (days * 24 - h) / 24, days=days)  # fmt: skip
    for metric, v in (("commit_gb", 10.0), ("commit_limit_gb", 16.8)):
        s = Series("perf", "system:memory", metric, "GB")
        st.write([Sample(s, NOW - 120, 1, v, v, v, v)], [])


def test_trd001_memory_climbing_with_the_days_to_the_commit_limit(st):
    memory(st, 100)
    (f,) = run(ctx(st), "TRD-001")
    assert f.subject == "memory" and f.severity.label == "low"
    assert "about 100 MB a day" in f.summary and "about 70 days away" in f.summary
    assert "Committed memory: 10.0 of 16.8 GB" in f.evidence


def test_trd001_not_for_flat_memory(st):
    memory(st, 10)
    assert run(ctx(st), "TRD-001") == []


def test_trd001_fast_climb_is_high_and_a_restart_starts_over(st, tmp_path):
    memory(st, 1500)  # 6.8 GB of headroom gone in under 5 days
    (f,) = run(ctx(st), "TRD-001")
    assert f.severity.label == "high"
    with Store(tmp_path / "other.db", free_bytes=lambda: 10 << 30) as s2:
        memory(s2, 100)
        s2.write([], [Event(NOW - 2 * DAY, "bilog", "bi_started", "", {})])  # 2 days: too short
        assert run(ctx(s2), "TRD-001") == []


# --- TRD-002 to TRD-005 -----------------------------------------------------------------


def test_trd002_slower_link_on_most_days(st):
    hourly(
        st,
        "ping",
        "camera:gate",
        "rtt_ms",
        lambda h: 5.0,
        p95=lambda h: 40.0 if h <= 7 * 24 else 12.0,
    )
    hourly(st, "ping", "camera:gate", "loss_pct", lambda h: 0.0)
    (f,) = run(ctx(st, bi=bi_with(camera("gate"))), "TRD-002")
    assert f.subject == "gate" and f.key == "TRD-002@camera:gate"
    assert "40 ms in the last 7 days, 12 ms in the 14 days before" in f.evidence[0]


def test_trd002_a_steady_link_and_one_bad_day(st):
    hourly(st, "ping", "device:router", "rtt_ms", lambda h: 2.0,
           p95=lambda h: 80.0 if 24 < h <= 48 else 3.0)  # fmt: skip
    hourly(st, "ping", "device:router", "loss_pct", lambda h: 0.0)
    assert run(ctx(st), "TRD-002") == []


def test_trd003_losses_from_none_to_eleven_a_day(st):
    hourly(st, "ping", "camera:gate", "loss_pct", lambda h: 0.0)  # the monitor recorded
    events = [Event(NOW - d * DAY - i * 600, "bilog", "stream_loss", "camera:gate", {})
              for d in range(7) for i in range(11)]  # fmt: skip
    st.write([], events)
    (f,) = run(ctx(st, bi=bi_with(camera("gate"))), "TRD-003")
    assert "about 11 times a day in the last 7 days, 0 in the 14 days before" in f.summary


def test_trd004_fewer_frames(st):
    hourly(st, "api", "camera:gate", "fps", lambda h: 8.0 if h <= 7 * 24 else 15.0)
    (f,) = run(ctx(st, bi=bi_with(camera("gate"))), "TRD-004")
    assert "about 8.0 a second in the last 7 days, 15.0" in f.summary


def test_trd005_ai_slower(st):
    hourly(st, "bilog", "camera:gate", "ai_ms", lambda h: 1500.0 if h <= 7 * 24 else 700.0)
    (f,) = run(ctx(st, bi=bi_with(camera("gate"))), "TRD-005")
    assert "1.5 s a check in the last 7 days, 0.7 s" in f.summary


def test_trend_checks_need_ten_days_of_history(st):
    hourly(st, "ping", "camera:gate", "loss_pct", lambda h: 0.0, days=5)
    missing = unevaluated(ctx(st))
    assert "TRD-002" in missing and "less than 10 days" in missing["TRD-002"]
    assert "TRD-001" not in missing  # only needs the current run
    assert "TRD-003" in unevaluated(Context())


# --- the table for the dashboard and the daily report ------------------------------------


def rows_by(st, **kw):
    return {(r["subject"], r["metric"]): r for r in trend_rows(st, NOW, **kw)}


def test_trend_rows_say_what_moved_and_whether_it_is_worse(st):
    hourly(st, "api", "camera:gate", "fps", lambda h: 8.0 if h <= 7 * 24 else 15.0, roll=False)
    hourly(st, "api", "camera:pool", "fps", lambda h: 15.0, roll=False)  # the same
    hourly(st, "api", "camera:gate", "bps", lambda h: 1e6 if h <= 7 * 24 else 5e5, roll=False)
    hourly(st, "bilog", "camera:gate", "ai_ms", lambda h: 500.0 if h <= 7 * 24 else 900.0)  # better
    rows = rows_by(st)
    fps = rows[("camera:gate", "fps")]
    assert (fps["direction"], fps["verdict"], fps["change_pct"]) == ("down", "worse", -47)
    assert fps["recent"] == 8.0 and fps["base"] == 15.0 and fps["label"] == "Frame rate"
    assert rows[("camera:pool", "fps")]["verdict"] == "same"
    bit = rows[("camera:gate", "bps")]  # no good or bad direction: "changed", in Mbit/s
    assert bit["verdict"] == "changed" and bit["unit"] == "Mbit/s" and bit["recent"] == 8.0
    assert rows[("camera:gate", "ai_ms")]["verdict"] == "better"


def test_trend_rows_ignore_small_and_unsteady_changes(st):
    hourly(st, "api", "camera:a", "fps", lambda h: 14.5 if h <= 7 * 24 else 15.0, roll=False)
    hourly(st, "api", "camera:b", "fps", lambda h: 8.0 if 24 < h <= 3 * 24 else 15.0)  # 2 days
    rows = rows_by(st)
    assert rows[("camera:a", "fps")]["verdict"] == "same"
    assert rows[("camera:b", "fps")]["verdict"] == "same"  # held on fewer than 5 of 7 days


def test_trend_rows_stream_losses_a_day_and_new_losses(st):
    hourly(st, "ping", "camera:gate", "loss_pct", lambda h: 0.0)
    st.write([], [Event(NOW - d * DAY - i * 600, "bilog", "stream_loss", "camera:gate", {})
                  for d in range(7) for i in range(11)])  # fmt: skip
    r = rows_by(st)[("camera:gate", "stream_loss")]
    assert (r["verdict"], r["direction"], r["recent"], r["base"]) == ("worse", "up", 11.0, 0.0)
    assert r["change_pct"] is None  # it was zero: "new"


def test_trend_rows_need_ten_days(st):
    hourly(st, "api", "camera:gate", "fps", lambda h: 8.0 if h <= 3 * 24 else 15.0, days=6)
    assert trend_rows(st, NOW) == []
