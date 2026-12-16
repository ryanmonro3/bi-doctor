"""Fixes from the independent review of 0.6 (review-0.6.md): each test is one case the
review found wrong or untested."""

from datetime import date, datetime

from bidoctor.analysis.changes import change_points, changes_report
from bidoctor.analysis.trends import MIN_DAY_HOURS, loss_days
from bidoctor.analysis.usage import usage_counts
from bidoctor.monitor.store import DAY, Event
from bidoctor.monitor.summary import Sample, Series
from bidoctor.rules.coverage import unevaluated
from bidoctor.rules.engine import Context
from test_changes import UPDATE, after, started
from test_checks_05 import NOW
from test_rules import bi_with, camera, run
from test_trends import ctx, hourly, st  # noqa: F401 - the store fixture
from test_usage import item

HOUR = 3600


def rows_between(source, key, metric, value, first_h, last_h):
    """One sample an hour from ``first_h`` to ``last_h`` hours ago."""
    s = Series(source, key, metric, "")
    return [Sample(s, NOW - h * HOUR, 60, value, value, value, value)
            for h in range(first_h, last_h, -1)]  # fmt: skip


def test_a_series_that_stopped_is_not_judged_on_its_last_days(st):  # noqa: F811
    # Frame rates fell from 15 to 8 ten days ago, then the camera was removed; the monitor
    # (pings) kept recording until now.
    rows = rows_between("api", "camera:gate", "fps", 15.0, 31 * 24, 17 * 24)
    rows += rows_between("api", "camera:gate", "fps", 8.0, 17 * 24, 10 * 24)
    st.write(rows, [])
    hourly(st, "ping", "camera:pool", "loss_pct", lambda h: 0.0)
    bi = bi_with(camera("gate"), camera("pool"))
    assert run(ctx(st, bi=bi), "TRD-004") == []  # nothing in the last 7 days to compare


def test_days_with_few_ping_hours_are_not_zero_loss_days():
    day = datetime(2026, 12, 1, 0, 0).timestamp()
    hours = [day + i * HOUR for i in range(MIN_DAY_HOURS)]  # a full day
    hours += [day + DAY + i * HOUR for i in range(MIN_DAY_HOURS - 1)]  # one hour short
    hours += [day + 2 * DAY + i * HOUR for i in range(MIN_DAY_HOURS)]  # in progress
    out = loss_days(hours, {"camera:a": [int(day) + 5]}, None, exclude=date(2026, 12, 3))
    assert out == {"camera:a": {date(2026, 12, 1): 1.0}}


def test_a_start_after_a_crash_is_a_start(st):  # noqa: F811
    st.write([], [
        started("6.1.6.2", NOW - 20 * DAY),
        Event(UPDATE, "bilog", "bi_restarted_after_crash", "", {"version": "6.1.6.3"}),
    ])  # fmt: skip
    (p,) = change_points(st, NOW - 30 * DAY, NOW)
    assert p.kinds == ["update"] and p.to_version == "6.1.6.3" and p.ts == UPDATE


def test_trd001_says_so_when_it_did_not_see_the_start(st):  # noqa: F811
    from test_trends import memory

    memory(st, 100)
    (f,) = run(ctx(st), "TRD-001")
    assert "over the last" in f.summary and "did not see it start" in f.summary
    assert f.evidence[0].startswith("Data from")
    st.write([], [started("6.1.6.3", NOW - 12 * DAY)])
    (g,) = run(ctx(st), "TRD-001")
    assert "since it last started" in g.summary and g.evidence[0].startswith("Running since")


def memory_with_dip(st, drop_handles):  # noqa: F811
    """Memory climbing 100 MB a day for 12 days, with one hour 6 days ago at 1 GB."""
    hourly(st, "perf", "process:blueiris", "private_mb",
           lambda h: 1000.0 if h == 6 * 24 else 3400.0 + 100 * (12 * 24 - h) / 24,
           days=12, roll=False)  # fmt: skip
    hourly(
        st,
        "perf",
        "process:blueiris",
        "handles",
        lambda h: 100.0 if (drop_handles and h == 6 * 24) else 1800.0,
        days=12,
        roll=False,
    )
    for metric, v in (("commit_gb", 10.0), ("commit_limit_gb", 16.8)):
        s = Series("perf", "system:memory", metric, "GB")
        st.write([Sample(s, NOW - 120, 1, v, v, v, v)], [])
    st.rollup(now=NOW + HOUR)


def test_trd001_a_restart_needs_memory_and_handles_to_drop_together(st):  # noqa: F811
    memory_with_dip(st, drop_handles=False)  # memory alone: not a restart
    (f,) = run(ctx(st), "TRD-001")
    assert "did not see it start" in f.summary


def test_trd001_memory_and_handles_dropping_together_is_a_restart(st):  # noqa: F811
    memory_with_dip(st, drop_handles=True)
    fs = run(ctx(st), "TRD-001")
    assert fs and all("since it last started" in f.summary for f in fs)


def test_coverage_names_what_each_trend_check_needs(st):  # noqa: F811
    hourly(st, "ping", "camera:gate", "loss_pct", lambda h: 0.0, days=12)
    missing = unevaluated(ctx(st))
    assert "no data from Blue Iris's web API" in missing["TRD-004"]
    assert "no AI check times" in missing["TRD-005"]
    assert "TRD-001" not in missing and "TRD-002" not in missing
    assert "TRD-004" in unevaluated(Context())  # no store at all


def test_trd001_needs_three_days(st):  # noqa: F811
    hourly(st, "ping", "camera:gate", "loss_pct", lambda h: 0.0, days=2)
    assert "less than 3 days" in unevaluated(ctx(st))["TRD-001"]


def test_the_precursor_period_starts_where_the_minute_data_does(st):  # noqa: F811
    from bidoctor.rules.trends import LOOKBACK, _span_start

    st.write(rows_between("ping", "camera:gate", "loss_pct", 0.0, 3 * 24, 0), [])
    assert _span_start(ctx(st), NOW) == NOW - 3 * 24 * HOUR  # not 28 days back
    assert LOOKBACK == 28 * DAY


def test_the_precursor_candidates_are_read_once_for_both_checks(st, monkeypatch):  # noqa: F811
    from bidoctor.analysis import precursors as pre
    from test_precursors import burst_store, crash_store

    crash_store(st)
    burst_store(st)
    calls = []
    real = pre.condition_candidates
    monkeypatch.setattr(
        pre, "condition_candidates", lambda *a, **k: calls.append(1) or real(*a, **k)
    )
    from bidoctor.rules.engine import run_rules

    c = ctx(st, bi=bi_with(camera("gate")))
    run_rules(c, only=["TRD-007", "TRD-008"])
    assert len(calls) == 1


def test_usage_counts_long_open_findings_and_leaves_out_retired_checks(st):  # noqa: F811
    d = DAY
    old = item("NET-003@camera:a", "NET-003")
    st.update_findings([old], NOW - 50 * d)  # open before the 30 days
    st.update_findings([old], NOW - 20 * d)
    for k in range(1, 20):
        st.update_findings([old], NOW - (20 - k) * d)  # still seen: stays open
    st.write([], [Event(NOW - 5 * d, "findings", "finding_opened", "NET-002@camera:a",
                        {"rule_id": "NET-002"})])  # fmt: skip
    rows = {r["rule_id"]: r for r in usage_counts(st, NOW)}
    assert rows["NET-003"]["days_open"] >= 29 and rows["NET-003"]["opened"] == 0
    assert rows["NET-003"]["open_now"] == 1
    assert "NET-002" in rows  # no filter: shown as it was recorded
    kept = {r["rule_id"] for r in usage_counts(st, NOW, known={"NET-003"})}
    assert kept == {"NET-003"}


def test_planned_shutdown_crashes_are_not_counted_after_an_update(st):  # noqa: F811
    two = [started("6.1.6.2", NOW - 20 * DAY), started("6.1.6.3", UPDATE)]
    st.write([], two)
    hourly(st, "api", "camera:gate", "fps", lambda h: after(h, 15.0, 15.0))
    when = [UPDATE + (i + 1) * DAY for i in range(3)]
    st.write([], [Event(t, "winevents", "crash", "", {}) for t in when]
             + [Event(t - 100, "winevents", "planned_shutdown", "", {}) for t in when])  # fmt: skip
    (c,) = [c for c in changes_report(st, NOW - 30 * DAY, NOW) if "update" in c["kinds"]]
    assert (c["crashes_before"], c["crashes_after"]) == (0, 0)


def test_trd006_a_restart_does_not_make_blue_iris_look_better(st):  # noqa: F811
    st.write([], [started("6.1.6.2", NOW - 20 * DAY), started("6.1.6.3", UPDATE)])
    hourly(st, "api", "camera:gate", "fps", lambda h: after(h, 8.0, 15.0), roll=False)
    hourly(st, "bilog", "camera:gate", "ai_ms", lambda h: after(h, 900.0, 500.0), roll=False)
    hourly(st, "perf", "process:blueiris", "private_mb", lambda h: after(h, 3000.0, 9000.0))
    (f,) = run(ctx(st, bi=bi_with(camera("gate"))), "TRD-006")
    assert "0 got better" in " ".join(f.evidence)  # the memory drop is the restart


def test_sparse_series_still_compare_before_and_after(st):  # noqa: F811
    st.write([], [started("6.1.6.2", NOW - 20 * DAY), started("6.1.6.3", UPDATE)])
    s = Series("bilog", "camera:gate", "ai_ms", "ms")
    rows = []
    for d in range(20):  # 5 hours with AI checks a day
        for h in range(5):
            t = NOW - d * DAY - (10 + h) * HOUR
            v = 1500.0 if t >= UPDATE else 700.0
            rows.append(Sample(s, t, 6, v, v, v, v))
    st.write(rows, [])
    st.rollup(now=NOW + HOUR)
    (c,) = [c for c in changes_report(st, NOW - 30 * DAY, NOW) if "update" in c["kinds"]]
    assert any(r["metric"] == "ai_ms" and r["verdict"] == "worse" for r in c["rows"])
