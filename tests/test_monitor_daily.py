"""The daily report: building, writing, retention, the collector and the command."""

import json
from datetime import date, datetime, timedelta

import pytest

from bidoctor.cli.main import main
from bidoctor.core.paths import Paths
from bidoctor.monitor import daily
from bidoctor.monitor.collectors.dailyreport import DailyReportCollector
from bidoctor.monitor.store import Event, Store
from bidoctor.monitor.summary import Sample, Series

DAY = date(2026, 11, 22)
LO, HI = daily.day_bounds(DAY)
NAMES = {"camera:gate": "Front <Gate>", "camera:pool": "Pool Cam", "device:router": "Router"}
LIMITS = {"folder:new": {"size_limit_gb": 900.0, "age_limit_hours": None}}


@pytest.fixture(autouse=True)
def isolated_home(tmp_path, monkeypatch):
    monkeypatch.setenv("BIDOCTOR_HOME", str(tmp_path))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "user"))
    return tmp_path


def fill(st, lo=LO, minutes=720):
    samples = []
    for m in range(minutes):
        t = lo + m * 60
        for key, loss in (("camera:gate", 10.0 if m < 60 else 0.0), ("device:router", 0.0)):
            samples.append(Sample(Series("ping", key, "loss_pct", "%"), t, 60, loss, 0, 100, 100))
            samples.append(Sample(Series("ping", key, "rtt_ms", "ms"), t, 60, 4.0, 1, 30, 9))
        samples.append(Sample(Series("api", "camera:gate", "fps", "fps"), t, 4, 15.0 - (m == 5)))
        samples.append(Sample(Series("api", "camera:gate", "bps", "B/s"), t, 4, 500_000.0))
        samples.append(Sample(Series("port", "camera:gate", "port_ok_pct", "%"), t, 1, 100.0))
    samples.append(Sample(Series("api", "folder:new", "used_mb", "MB"), lo + 600, 1, 921_600.0))
    samples.append(Sample(Series("api", "folder:new", "age_h", "h"), lo + 600, 1, 130.0))
    samples.append(Sample(Series("ping", "camera:gate", "loss_pct", "%"), HI + 60, 60, 100.0))
    events = [
        Event(lo + 100, "bilog", "stream_loss", "camera:gate", {}),
        Event(lo + 200, "bilog", "stream_loss", "camera:gate", {}),
        Event(lo + 210, "bilog", "reconnected", "camera:gate", {}),
        Event(lo + 300, "api", "no_signal_count", "camera:pool", {"count": 9, "added": 2}),
        Event(lo + 400, "api", "camera_down", "camera:pool", {}),
        Event(lo + 700, "api", "camera_up", "camera:pool", {"down_s": 300}),
        Event(
            lo + 900, "api", "camera_down_ended", "camera:pool", {"down_s": 120, "reason": "paused"}
        ),
        Event(lo + 500, "bilog", "ai_check", "camera:pool", {"ms": 1000, "found": True}),
        Event(lo + 501, "bilog", "ai_check", "camera:pool", {"ms": 3000, "found": False}),
        Event(
            lo + 3600, "winevents", "crash", "", {"signature": "BlueIris.exe+0xd36ab2 (c0000005)"}
        ),
        Event(lo + 3700, "bilog", "bi_restarted_after_crash", "", {}),
        Event(lo + 4000, "bilog", "decoder_issue", "camera:gate", {"kind": "hw_decode_failed"}),
        Event(lo + 4100, "winevents", "display_reset", "", {}),
        Event(lo + 5000, "settings", "settings_changed", "", {"changes": [{"path": "cam/fps"}]}),
        Event(lo + 6000, "bilog", "folder_over_quota", "folder:new", {}),
        Event(HI + 10, "bilog", "stream_loss", "camera:gate", {}),  # the next day
    ]
    st.write(samples, events)
    st.update_findings([{"key": "NET-001@camera:gate", "rule_id": "NET-001", "subject": "Gate",
                         "title": "Camera loses its stream often", "severity": "high"}],
                       lo + 7000)  # fmt: skip
    st.add_note("new PoE switch", lo + 8000)


@pytest.fixture
def store(tmp_path):
    with Store(tmp_path / "data" / "monitor.db", free_bytes=lambda: 10 << 30) as st:
        yield st


def test_build_daily(store):
    fill(store)
    d = daily.build_daily(store, DAY, NAMES, LIMITS)
    assert d["schema"] == "bi-doctor/daily" and d["date"] == "2026-11-22"
    assert d["coverage_pct"] == 50.0
    gate = next(c for c in d["cameras"] if c["subject"] == "camera:gate")
    assert (gate["stream_losses"], gate["reconnects"], gate["fps_lowest_minute"]) == (2, 1, 14.0)
    assert gate["link"]["loss_pct"] == pytest.approx(10 / 12, abs=0.05)
    assert gate["link"]["rtt_ms"] == 4.0 and gate["link"]["port_ok_pct"] == 100.0
    assert gate["main_mbit"] == 4.0
    pool = next(c for c in d["cameras"] if c["subject"] == "camera:pool")
    assert (pool["no_signal_api"], pool["offline"], pool["offline_minutes"]) == (2, 1, 7)
    assert (pool["ai_checks"], pool["ai_median_ms"]) == (2, 2000)
    assert [x["name"] for x in d["devices"]] == ["Router"]
    (crash,) = d["crashes"]
    assert crash["during_shutdown"] is False and crash["signature"].startswith("BlueIris.exe")
    assert d["blue_iris_starts"] == 1
    assert d["errors"]["decoder_issue"] == {"hw_decode_failed": 1}
    assert d["system_events"] == {"display_reset": 1}
    (folder,) = d["folders"]
    assert (folder["used_gb"], folder["size_limit_gb"], folder["over_quota_deletes"]) == (
        900.0, 900.0, 1)  # fmt: skip
    assert d["settings_changes"][0]["paths"] == ["cam/fps"]
    assert d["notes"] == [{"ts": LO + 8000, "text": "new PoE switch"}]
    assert d["findings"]["opened"][0]["title"] == "Camera loses its stream often"
    assert d["findings"]["open_at_end"] == 1
    lines = daily.headline(d)
    assert lines[0] == "Blue Iris crashed 1 time."
    assert lines[1] == "Most stream losses: Front <Gate> (2), Pool Cam (2)."
    assert "The monitor recorded 50% of the day." in lines


def test_write_daily_and_prune(store, tmp_path):
    fill(store)
    page = daily.write_daily(daily.build_daily(store, DAY, NAMES, LIMITS), tmp_path)
    html = page.read_text(encoding="utf-8")
    assert "Front &lt;Gate&gt;" in html and "<Gate>" not in html
    assert "../../crashes/" in html and "new PoE switch" in html
    assert json.loads((page.parent / "daily.json").read_text())["date"] == "2026-11-22"
    (tmp_path / "daily" / "2025-01-01").mkdir()
    (tmp_path / "daily" / "notes").mkdir()
    assert daily.prune(tmp_path, DAY) == 1
    assert (tmp_path / "daily" / "notes").exists() and page.exists()


def test_quiet_day(store):
    fill(store, minutes=1440)
    store.db.execute("DELETE FROM events")
    store.db.commit()
    d = daily.build_daily(store, DAY, NAMES, {})
    assert daily.headline(d)[:2] == ["No Blue Iris crash.", "No camera lost its stream."]
    assert d["coverage_pct"] == 100.0


def test_collector_writes_yesterday_after_0005(isolated_home):
    paths = Paths(isolated_home)
    with Store(paths.data / "monitor.db", free_bytes=lambda: 10 << 30) as st:
        fill(st)
    next_day = datetime(2026, 11, 23)
    clock = {"t": next_day + timedelta(minutes=3)}
    c = DailyReportCollector(paths, NAMES, LIMITS, local_now=lambda _now: clock["t"])
    assert c.collect(0) == []  # 00:03: the day before yesterday has no data
    assert c.last_date == "2026-11-21"
    clock["t"] = next_day + timedelta(minutes=6)
    (ev,) = c.collect(0)
    assert ev.data == {"date": "2026-11-22", "folder": "2026-11-22"}
    assert (paths.reports / "daily" / "2026-11-22" / "daily.html").exists()
    assert c.collect(0) == []
    c2 = DailyReportCollector(paths, NAMES, LIMITS, local_now=lambda _now: clock["t"])
    c2.restore(c.state())
    assert c2.collect(0) == []


def test_report_daily_command(isolated_home, capsys, monkeypatch):
    monkeypatch.setattr("bidoctor.cli.incident_cmd._names", lambda: NAMES)
    monkeypatch.setattr("bidoctor.cli.incident_cmd._folder_limits", lambda: LIMITS)
    assert main(["report", "daily", "--date", "2026-11-22", "--no-open"]) == 1  # no store
    with Store(isolated_home / "data" / "monitor.db", free_bytes=lambda: 10 << 30) as st:
        fill(st)
    assert main(["report", "daily", "--date", "2026-11-22", "--no-open"]) == 0
    out = capsys.readouterr().out
    assert "daily.html" in out and "Blue Iris crashed 1 time." in out
    assert main(["report", "daily", "--date", "2026-11-20", "--no-open"]) == 1
    assert main(["report", "daily", "--date", "22/11/2026", "--no-open"]) == 2


def test_every_camera_dropping_at_once_is_in_the_headline(store):
    from bidoctor.monitor.daily import build_daily, headline

    keys = ("camera:a", "camera:b", "camera:c")
    store.write(
        [], [Event(LO + 1000 + i, "bilog", "stream_loss", k, {}) for i, k in enumerate(keys)]
    )
    d = build_daily(store, DAY, {k: k[7:] for k in keys})
    assert d["same_moment_losses"] == 1
    assert any("at the same moment once" in line for line in headline(d))


def test_daily_trends_only_what_moved_and_the_report_shows_it(store):
    from bidoctor.report import daily_html

    end = HI
    rows = []
    s = Series("api", "camera:gate", "fps", "fps")
    for h in range(21 * 24, 0, -1):
        t = end - h * 3600
        v = 8.0 if h <= 7 * 24 else 15.0
        rows.append(Sample(s, t, 60, v, v, v, v))
    store.write(rows, [])
    store.rollup(now=end + 3600)
    d = daily.build_daily(store, DAY, NAMES, {})
    (r,) = [r for r in d["trends"] if r["metric"] == "fps"]
    assert r["name"] == "Front <Gate>" and r["verdict"] == "worse" and r["change_pct"] == -47
    html = daily_html.render(d)
    assert "<h2>Trends</h2>" in html and "&darr; -47%" in html
    assert "Front <Gate>" not in html and "Front &lt;Gate&gt;" in html  # escaped
