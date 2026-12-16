"""The dashboard document from a synthetic store: grids, gaps, events, coverage."""

import json

import pytest

from bidoctor.dashboard.data import RANGES, SCHEMA, SCHEMA_VERSION, _round, build
from bidoctor.monitor.store import Event, Store
from bidoctor.monitor.summary import Sample, Series

DAY, HOUR, MIN = 86400, 3600, 60
NOW = 1_796_000_000 // HOUR * HOUR  # a whole hour
FPS = Series("api", "camera:gate", "fps", "fps")
RTT = Series("ping", "camera:gate", "rtt_ms", "ms")
CPU = Series("perf", "process:blueiris", "cpu_pct", "%")
AI = Series("bilog", "camera:gate", "ai_ms", "ms")
LOGINS = Series("bilog", "where:local", "logins_ok", "")


@pytest.fixture
def store(tmp_path):
    with Store(tmp_path / "monitor.db", free_bytes=lambda: 10 << 30) as st:
        yield st


def minutes(series, start, end, value, **kw):
    """One sample a minute in [start, end)."""
    return [Sample(series, t, kw.get("n", 4), value, kw.get("lo", value), kw.get("hi", value),
                   kw.get("p95", value)) for t in range(start, end, MIN)]  # fmt: skip


def ev(source, kind, subject="", **data):
    return Event(NOW - HOUR, source, kind, subject, data)


def fill(st):
    """Two days: everything every minute, except a 30-minute stretch two hours ago when
    the monitor was stopped, and an hour of no API data (Blue Iris web server down)."""
    start = NOW - 2 * DAY
    stop_lo, stop_hi = NOW - 2 * HOUR, NOW - 2 * HOUR + 30 * MIN
    api_lo, api_hi = NOW - 6 * HOUR, NOW - 5 * HOUR
    rows = []
    for lo, hi in ((start, stop_lo), (stop_hi, NOW)):
        rows += minutes(RTT, lo, hi, 20.0, p95=80.0)
        rows += minutes(CPU, lo, hi, 9.0)
        rows += [s for s in minutes(FPS, lo, hi, 15.0) if not api_lo <= s.ts < api_hi]
    rows += minutes(AI, NOW - HOUR, NOW - HOUR + 5 * MIN, 700.0, n=2)
    rows += minutes(LOGINS, NOW - HOUR, NOW - HOUR + MIN, 1.0)
    st.write(rows)
    st.rollup(NOW)


def test_document_shape_and_ranges(store):
    fill(store)
    doc = build(store, NOW, names={"camera:gate": "Gate"}, connections={"camera:gate": "wifi"})
    assert doc["schema"] == SCHEMA and doc["schema_version"] == SCHEMA_VERSION == 1
    assert doc["names"] == {"camera:gate": "Gate"} and doc["connections"]["camera:gate"] == "wifi"
    for name, (span, step, _) in RANGES.items():
        r = doc["ranges"][name]
        assert r["to"] == NOW and r["from"] == NOW - span and r["step"] == step
        assert all(len(s["values"]) == r["points"] == span // step for s in r["series"])
    json.dumps(doc)  # plain JSON, no NaN or objects


def test_minute_grid_keeps_gaps_as_nulls(store):
    fill(store)
    r = build(store, NOW)["ranges"]["24h"]
    rtt = next(s for s in r["series"] if s["metric"] == "rtt_ms")
    i = (NOW - 2 * HOUR - r["from"]) // MIN
    assert rtt["values"][i - 1] == 20 and rtt["values"][i] is None  # stopped: a gap
    assert rtt["values"][i + 29] is None and rtt["values"][i + 30] == 20
    assert rtt["p95"][0] == 80 and "min" not in rtt  # per-minute range: no min/max arrays


def test_coarser_ranges_aggregate_and_keep_gaps(store):
    fill(store)
    doc = build(store, NOW)
    week = doc["ranges"]["7d"]
    fps = next(s for s in week["series"] if s["metric"] == "fps")
    assert set(v for v in fps["values"] if v is not None) == {15}
    assert fps["values"][0] is None  # five days before the store began
    assert fps["min"][-1] == 15 and fps["max"][-1] == 15
    month = doc["ranges"]["30d"]
    cpu = next(s for s in month["series"] if s["metric"] == "cpu_pct")
    assert cpu["values"][-1] == 9 and cpu["values"][0] is None  # from the hourly table


def test_counts_for_log_series_and_logins_left_out(store):
    fill(store)
    r = build(store, NOW)["ranges"]["24h"]
    ai = next(s for s in r["series"] if s["metric"] == "ai_ms")
    assert sum(n for n in ai["n"] if n) == 10  # 5 minutes x 2 checks
    assert not any(s["metric"].startswith("logins_") for s in r["series"])


def test_events_keep_only_listed_fields(store):
    fill(store)
    addr = "192.0.2.7"
    store.write(
        events=[
            ev("bilog", "stream_loss", "camera:gate", line=f"Signal: from {addr}"),
            ev("api", "camera_down", "camera:gate", error="x" * 500, ip=addr),
            ev("bilog", "login", ok=False, where="outside"),
            ev("bilog", "folder_over_quota", "folder:new"),
            ev("bilog", "ai_check", "camera:gate", ms=700, found=True),
            ev("bilog", "log_gap", reason="r" * 500, file=r"C:\BlueIris\log\x.txt"),
            ev("winevents", "crash", signature="BlueIris.exe+0x1", version="6.1", x=1),
        ]
    )
    events = build(store, NOW)["events"]
    kinds = [e["kind"] for e in events]
    assert kinds == ["stream_loss", "camera_down", "log_gap", "crash"]
    loss, down, gap, crash = events
    assert "data" not in loss  # the log line (which can hold an address) is not kept
    assert "data" not in down  # Blue Iris's error text is not kept either
    assert gap["data"] == {"reason": "r" * 120}  # long text is cut
    assert crash["data"] == {"signature": "BlueIris.exe+0x1", "version": "6.1"}
    assert "192.0.2.7" not in json.dumps(events)


def test_settings_changes_are_names_only(store):
    fill(store)
    change = {"path": "cameras/gate/watchdog/timeout", "old": 10, "new": "secret-value"}
    store.write(events=[ev("settings", "settings_changed", changes=[change])])
    (s,) = build(store, NOW)["settings_changes"]
    assert s["paths"] == ["cameras/gate/watchdog/timeout"]
    assert "secret-value" not in json.dumps(s)


def test_notes_and_findings_over_time(store):
    fill(store)
    store.add_note("new access point", NOW - 3 * HOUR)
    f = {"key": "NET-003@camera:gate", "rule_id": "NET-003", "subject": "Gate",
         "title": "High latency", "severity": "medium"}  # fmt: skip
    store.update_findings([f], NOW - 2 * DAY + HOUR)  # opened
    store.update_findings([], NOW - DAY + 2 * HOUR)  # 24 h unseen: resolved
    store.update_findings([f], NOW - 3 * HOUR)  # opened again
    doc = build(store, NOW)
    assert doc["notes"] == [{"ts": NOW - 3 * HOUR, "text": "new access point"}]
    (tracked,) = doc["findings"]
    assert tracked["key"] == "NET-003@camera:gate" and tracked["severity"] == "medium"
    assert tracked["spans"] == [
        [NOW - 2 * DAY + HOUR, NOW - DAY + 2 * HOUR],
        [NOW - 3 * HOUR, None],
    ]


def test_coverage_separates_monitor_stopped_from_a_source_not_seen(store):
    fill(store)
    cov = build(store, NOW)["coverage"]
    assert [NOW - 2 * HOUR, NOW - 2 * HOUR + 30 * MIN] in cov["monitor_gaps"]
    assert cov["first_sample"] == NOW - 2 * DAY
    assert cov["monitor_gaps"][0] == [NOW - 30 * DAY, NOW - 2 * DAY]  # before monitoring
    assert cov["source_gaps"]["api"] == [[NOW - 6 * HOUR, NOW - 5 * HOUR]]
    assert cov["source_gaps"]["ping"] == []  # ping was there whenever the monitor ran


def test_an_empty_store_gives_an_empty_but_valid_document(store):
    doc = build(store, NOW)
    assert all(r["series"] == [] for r in doc["ranges"].values())
    assert doc["events"] == [] and doc["coverage"]["first_sample"] is None


def test_rounding_keeps_four_significant_figures():
    assert _round(15.175) == 15.18 and _round(0.012345) == 0.01235 and _round(1234567.0) == 1235000
    assert _round(15.0) == 15 and isinstance(_round(15.0), int) and _round(None) is None
    assert _round(0) == 0 and _round(-2.5) == -2.5


def test_samples_grid_weights_by_count_and_keeps_extremes(store):
    store.write(
        [
            Sample(FPS, NOW, 1, 10.0, 9.0, 11.0, 11.0),
            Sample(FPS, NOW + MIN, 3, 20.0, 18.0, 25.0, 24.0),
            Sample(FPS, NOW + 15 * MIN, 2, 5.0, 5.0, 5.0, 5.0),  # the next step
        ]
    )
    a, b = store.samples_grid(NOW, NOW + 30 * MIN, 15 * MIN)
    assert (a.ts, a.n, a.value, a.min, a.max, a.p95) == (NOW, 4, 17.5, 9.0, 25.0, 24.0)
    assert (b.ts, b.n, b.value) == (NOW + 15 * MIN, 2, 5.0)


def test_the_time_zone_is_in_the_document(store):
    fill(store)
    tz = build(store, NOW)["timezone"]
    assert tz["name"] and tz["offsets"] and tz["offsets"][0][0] <= NOW - 30 * DAY
    assert all(isinstance(o, int) for _, o in tz["offsets"])
    assert [t for t, _ in tz["offsets"]] == sorted(t for t, _ in tz["offsets"])


def test_findings_carry_when_they_were_seen(store):
    fill(store)
    f = {"key": "NET-003@camera:gate", "rule_id": "NET-003", "subject": "Gate",
         "title": "High latency", "severity": "medium"}  # fmt: skip
    store.update_findings([f], NOW - 2 * DAY + HOUR)
    store.update_findings([], NOW - DAY + 2 * HOUR)
    store.update_findings([f], NOW - 3 * HOUR)
    (t,) = build(store, NOW)["findings"]
    # first_seen is when this occurrence started: the store resets it when a finding comes back.
    assert t["first_seen"] == NOW - 3 * HOUR and t["last_seen"] == NOW - 3 * HOUR
    assert t["times_opened"] == 2 and t["state"] == "open"


def test_a_store_without_samples_ends_the_period_now(store):
    import time

    doc = build(store)  # as bidoctor dashboard calls it, just after the monitor started
    assert abs(doc["now"] - time.time()) < 120
    assert doc["timezone"]["offsets"] and doc["coverage"]["monitor_gaps"] == []


def test_the_document_has_trends_and_they_are_empty_without_ten_days_of_history(tmp_path):
    from bidoctor.monitor.store import Store
    from bidoctor.monitor.summary import Sample, Series

    with Store(tmp_path / "m.db", free_bytes=lambda: 10 << 30) as st:
        s = Series("api", "camera:gate", "fps", "fps")
        st.write(
            [Sample(s, 1_800_000_000 - m * 60, 1, 15.0, 15.0, 15.0, 15.0) for m in range(60)], []
        )
        assert build(st, now=1_800_000_000)["trends"] == []
