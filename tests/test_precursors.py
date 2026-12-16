"""What comes before crashes and stream-loss bursts (0.6): analysis/precursors.py, TRD-007
and TRD-008, on synthetic monitor stores."""

import pytest

from bidoctor.analysis import precursors as pre
from bidoctor.monitor.store import DAY, Event
from bidoctor.monitor.summary import Sample, Series
from bidoctor.rules.coverage import unevaluated
from bidoctor.rules.engine import Context
from test_checks_05 import NOW
from test_rules import bi_with, camera, run
from test_trends import ctx, hourly, st  # noqa: F401 - the store fixture

MIN = 60


def minute_samples(st, source, key, metric, marks, value, others=0.0, span=2 * DAY):  # noqa: F811
    """Per-minute samples over the last ``span``: ``value`` at the marks, else ``others``."""
    s = Series(source, key, metric, "")
    hit = {m // 60 * 60 for m in marks}
    rows = []
    for t in range(NOW - span, NOW, 60):
        v = value if t in hit else others
        rows.append(Sample(s, t, 60, v, v, v, v))
    st.write(rows, [])


# --- the statistics ---------------------------------------------------------------------


def test_burst_starts():
    t = 1_000_000
    losses = [t, t + 30, t + 100, t + 5000, t + 5100, t + 9000, t + 9100, t + 9200, t + 9300]
    assert pre.burst_starts(losses) == [t, t + 9000]  # the middle pair is under 3
    assert pre.burst_starts([t, t + 700, t + 1400]) == []  # each gap over 10 minutes
    assert pre.burst_starts([]) == []


def test_covered_share_is_exact():
    # one mark: the 600 seconds after it, out of a 6000-second period
    assert pre.covered_share([1000], 600, 0, 6000) == pytest.approx(0.1)
    # two marks whose windows overlap are not counted twice
    assert pre.covered_share([1000, 1300], 600, 0, 6000) == pytest.approx(900 / 6000)
    assert pre.covered_share([], 600, 0, 6000) == 0.0
    assert pre.covered_share([5900], 600, 0, 6000) == pytest.approx(99 / 6000)  # clipped


def test_compare_counts_the_window_before_and_ranks_by_ratio():
    targets = [10_000, 20_000, 30_000, 40_000]
    near = pre.Candidate("near", "the thing", [t - 120 for t in targets])
    after = pre.Candidate("after", "after, not before", [t + 120 for t in targets])
    often = pre.Candidate("often", "all the time", list(range(0, 50_000, 300)))
    out = pre.compare(targets, [after, often, near], 600, 0, 50_000)
    names = [p.name for p in out]
    assert names[0] == "near" and "after" not in names  # only what came before counts
    best = out[0]
    assert (best.hits, best.targets, best.before_rate) == (4, 4, 1.0)
    assert best.base_rate == pytest.approx(4 * 600 / 50_000) and best.ratio > 15
    assert next(p for p in out if p.name == "often").ratio < 1.2  # always there: no signal


# --- TRD-007: crashes -------------------------------------------------------------------


def crash_store(st, with_cause=True, crashes=4):  # noqa: F811
    hourly(st, "ping", "camera:gate", "loss_pct", lambda h: 0.0, days=28)
    times = [NOW - (i + 1) * 3 * DAY for i in range(crashes)]
    ev = [Event(t, "winevents", "crash", "", {"signature": "x"}) for t in times]
    if with_cause:
        ev += [Event(t - 300, "winevents", "display_reset", "", {}) for t in times]
    ev += [
        Event(NOW - 1 * DAY - i * 20_000, "winevents", "display_reset", "", {}) for i in range(1)
    ]
    st.write([], ev)
    return times


def test_trd007_crashes_that_follow_the_same_thing(st):  # noqa: F811
    crash_store(st)
    (f,) = run(ctx(st), "TRD-007")
    assert f.severity.label == "low" and f.subject == "before crashes"
    assert (
        "4 of the last 4 Blue Iris crashes came within 30 minutes after graphics driver"
        in f.summary
    )
    assert "timing, not proof" in f.summary and "4 unplanned crashes" in f.evidence[-1]


def test_trd007_needs_three_unplanned_crashes_and_a_real_pattern(st):  # noqa: F811
    times = crash_store(st, with_cause=False)
    assert run(ctx(st), "TRD-007") == []  # nothing came before
    st.write([], [Event(t - 100, "winevents", "planned_shutdown", "", {}) for t in times[:2]])
    assert pre.unplanned_crashes(st, NOW - 30 * DAY, NOW) == sorted(times[2:])  # two were planned
    assert run(ctx(st), "TRD-007") == []  # 2 left: under 3


# --- TRD-008: bursts --------------------------------------------------------------------


def burst_store(st, cause="link", n=6):  # noqa: F811
    hourly(st, "ping", "camera:gate", "rtt_ms", lambda h: 5.0, days=21)
    starts = [NOW - (i + 1) * 6 * 3600 for i in range(n)]
    losses = [t + k * 20 for t in starts for k in range(4)]  # 6 bursts of 4 losses
    events = [Event(t, "bilog", "stream_loss", "camera:gate", {}) for t in losses]
    st.write([], events)
    if cause == "link":
        minute_samples(st, "ping", "camera:gate", "loss_pct", [t - 120 for t in starts], 60.0)
    elif cause == "others":
        st.write([], [Event(t - 90, "bilog", "stream_loss", "camera:pool", {}) for t in starts])
        minute_samples(st, "ping", "camera:gate", "loss_pct", [], 0.0)
    return starts


def test_trd008_bursts_that_follow_the_cameras_own_link(st):  # noqa: F811
    burst_store(st)
    (f,) = run(ctx(st, bi=bi_with(camera("gate"))), "TRD-008")
    assert f.subject == "gate" and f.key == "TRD-008@camera:gate"
    assert "6 of its 6 bursts" in f.summary and "packet loss on the camera's own link" in f.summary
    assert "check its cable" in f.fix[0]


def test_trd008_other_cameras_losing_streams_at_the_same_time(st):  # noqa: F811
    burst_store(st, cause="others")
    (f,) = run(ctx(st, bi=bi_with(camera("gate"), camera("pool"))), "TRD-008")
    assert "other cameras losing their streams" in f.summary and "switch" in f.fix[0]
    assert not any(e.startswith("stream losses:") for e in f.evidence)  # said once, not twice


def test_trd008_needs_five_bursts_and_a_pattern(st):  # noqa: F811
    burst_store(st, cause=None)
    assert run(ctx(st, bi=bi_with(camera("gate"))), "TRD-008") == []  # no cause found


def test_trd008_four_bursts_are_too_few(st):  # noqa: F811
    burst_store(st, n=4)
    assert run(ctx(st, bi=bi_with(camera("gate"))), "TRD-008") == []


def test_precursor_checks_need_the_monitor(st):  # noqa: F811
    assert {"TRD-007", "TRD-008"} <= set(unevaluated(Context()))
