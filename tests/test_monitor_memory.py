"""System memory: the perf collector's readings, crash pages and daily reports."""

import sys
from datetime import date

import pytest

from bidoctor.monitor import daily, incidents
from bidoctor.monitor.collectors.perf import SYSTEM, PerfCollector
from bidoctor.monitor.store import Event, Store
from bidoctor.monitor.summary import Sample, Series

GB = 2**30


class Source:
    pid = None  # Blue Iris not running: memory is still recorded

    def service_pid(self, name):
        return self.pid

    def system_memory(self):
        return 81.0, 16 * GB, 3 * GB, 20 * GB, 2 * GB  # 18 of 20 GB committed

    def gpu(self):
        return {}, {}


def test_system_memory_readings_without_blue_iris():
    out = {r.series.metric: round(r.value, 1) for r in PerfCollector(Source()).collect(1000)}
    assert out == {"ram_pct": 81.0, "commit_pct": 90.0, "commit_gb": 18.0, "commit_limit_gb": 20.0}
    assert {r.series.subject_key for r in PerfCollector(Source()).collect(1000)} == {SYSTEM}


def commit(ts, value, peak=None, limit=None):
    out = [Sample(Series("perf", SYSTEM, "commit_pct", "%"), ts, 4, value, value, peak or value)]
    if limit:
        out.append(Sample(Series("perf", SYSTEM, "commit_limit_gb", "GB"), ts, 4, limit))
    return out


def test_crash_page_calls_out_high_memory(tmp_path):
    t = 1_795_000_000 // 60 * 60 + 20
    with Store(tmp_path / "m.db", free_bytes=lambda: 10 << 30) as st:
        st.write(commit(t - 240, 85.0, 94.5) + commit(t - 1200, 99.0),
                 [Event(t, "winevents", "crash", "", {"signature": "x"})])  # fmt: skip
        d = incidents.build_crash(st, Event(t, "winevents", "crash", "", {"signature": "x"}))
    assert d["just_before"]["memory_pct"] == 94.5  # the 20-minute-old 99% is not "just before"
    assert d["just_before"]["headline"][0].startswith("Memory was 94% committed")
    assert any(s["metric"] == "commit_pct" for s in d["series"])


def test_daily_report_memory(tmp_path):
    day = date(2026, 11, 22)
    lo, _ = daily.day_bounds(day)
    with Store(tmp_path / "m.db", free_bytes=lambda: 10 << 30) as st:
        samples = []
        for m in range(60):
            samples += commit(lo + m * 60, 80.0, 93.0 if m < 5 else 82.0, 16.8 if m < 30 else 18.8)
            samples.append(Sample(Series("perf", SYSTEM, "ram_pct", "%"), lo + m * 60, 4, 81.0))
        samples.append(Sample(Series("ping", "device:router", "loss_pct", "%"), lo, 60, 0.0))
        st.write(samples)
        d = daily.build_daily(st, day)
    mem = d["memory"]
    assert (mem["commit_pct"], mem["commit_pct_max"], mem["minutes_over_90"]) == (80.0, 93.0, 5)
    assert (mem["commit_limit_gb_min"], mem["commit_limit_gb_max"]) == (16.8, 18.8)
    assert mem["ram_pct"] == 81.0
    assert ("Memory reached 93% of its limit, 5 minutes above 90% (Windows raised the limit "
            "from 16.8 to 18.8 GB).") in daily.headline(d)  # fmt: skip
    from bidoctor.report.daily_html import render

    assert "Committed, share of the limit" in render(d)


@pytest.mark.skipif(sys.platform != "win32", reason="Windows only")
def test_real_system_memory():
    from bidoctor.monitor.winperf import WindowsPerf

    p = WindowsPerf()
    try:
        load, ram, free, limit, commit_free = p.system_memory()
    finally:
        p.close()
    assert 0 < load <= 100 and 0 < free <= ram <= limit and 0 <= commit_free <= limit


def test_the_pc_uptime_is_recorded_in_hours():
    class WithUptime(Source):
        def system_uptime(self):
            return 90_000.0  # 25 hours

    out = PerfCollector(WithUptime()).collect(1000)
    (up,) = [r for r in out if r.series.metric == "uptime_h"]
    assert up.series.subject_key == "system:pc" and up.series.unit == "h" and up.value == 25.0
    assert not [r for r in PerfCollector(Source()).collect(1000) if r.series.metric == "uptime_h"]


@pytest.mark.skipif(sys.platform != "win32", reason="Windows only")
def test_real_system_uptime():
    from bidoctor.monitor.winperf import WindowsPerf

    p = WindowsPerf()
    try:
        assert 60 < p.system_uptime() < 365 * 86400
    finally:
        p.close()
