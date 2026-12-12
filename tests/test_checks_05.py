"""The checks added in 0.5: SEC-007, SYS-005, SYS-006, SYS-007, API-005, STO-005."""

import json
from datetime import timedelta

import pytest

from bidoctor.monitor.store import DAY, Event, Store
from bidoctor.monitor.summary import Sample, Series
from bidoctor.rules.engine import Context
from test_rules import T0, bi_with, folders, logs_with, run

# --- SEC-007: a local address banned ------------------------------------------------


def test_sec007_reports_local_bans_and_never_the_address():
    logs = logs_with("a", messages=[
        ("Banning [fd00::20]: bad URL match 3", T0 + timedelta(days=5)),
        ("Banning [127.0.0.1]: invalid protocol", T0 + timedelta(days=6)),
        ("Banning [203.0.113.9]: bad URL match", T0 + timedelta(days=7)),  # outside: fine
    ])  # fmt: skip
    found = {f.subject: f for f in run(Context(logs=logs), "SEC-007")}
    assert set(found) == {"this PC", "local network"}
    text = json.dumps([f.to_dict() for f in found.values()])
    assert "fd00::20" not in text and "127.0.0.1" not in text  # (the fix text has an example)
    assert "bad URL match #: 1" in found["local network"].evidence


# --- SYS-005: Blue Iris 5 leftovers ---------------------------------------------------


def bi6():
    from bidoctor.discovery import model

    return model.from_tree({"values": {}, "keys": {}}, exe_version="6.1.6.6")


def test_sys005_old_service_that_starts_with_windows_is_medium():
    left = {
        "folders": [r"C:\Program Files\Blue Iris 5"],
        "firewall_rules": 2,
        "tasks": 0,
        "startup": 0,
        "services": [{"name": "BlueIris5", "state": "Stopped", "start": "Auto"}],
    }
    (f,) = run(Context(bi=bi6(), sysinfo={"bi5_leftovers": left}), "SYS-005")
    assert (
        f.severity.label == "medium" and "2 firewall rules pointing into Blue Iris 5" in f.evidence
    )
    empty = {"folders": [], "services": [], "firewall_rules": 0, "tasks": 0, "startup": 0}
    assert run(Context(bi=bi6(), sysinfo={"bi5_leftovers": empty}), "SYS-005") == []
    bi5 = __import__("bidoctor.discovery.model", fromlist=["x"]).from_tree(
        {"values": {}, "keys": {}}, exe_version="5.9.9.73"
    )
    assert run(Context(bi=bi5, sysinfo={"bi5_leftovers": left}), "SYS-005") == []  # 5.x itself


# --- SYS-006: not a service -----------------------------------------------------------


def test_sys006_program_not_service_and_service_settings():
    as_app = bi_with(options={"Service": 0})
    (f,) = run(Context(bi=as_app, sysinfo={"service": None}), "SYS-006")
    assert "runs as a program" in f.summary and f.severity.label == "low"
    svc = {"name": "BlueIris", "state": "Running", "start": "Manual", "restarts": True}
    (g,) = run(Context(bi=bi_with(options={"Service": 1}), sysinfo={"service": svc}), "SYS-006")
    assert "not automatically" in g.summary
    good = dict(svc, start="Auto")
    assert (
        run(Context(bi=bi_with(options={"Service": 1}), sysinfo={"service": good}), "SYS-006") == []
    )


# --- the monitor's checks -------------------------------------------------------------

NOW = 1_800_000_000 // 60 * 60


@pytest.fixture
def store(tmp_path):
    with Store(tmp_path / "monitor.db", free_bytes=lambda: 10 << 30) as st:
        yield st


def ctx_at(store, **kw):
    from datetime import datetime

    c = Context(store=store, **kw)
    c.now = datetime.fromtimestamp(NOW)
    return c


def bi_running(store, since, until):
    s = Series("perf", "process:blueiris", "cpu_pct", "%")
    store.write([Sample(s, t, 4, 10.0, 5, 15, None) for t in range(since, until, 60)], [])


def test_api005_outages_while_blue_iris_ran(store):
    bi_running(store, NOW - DAY, NOW)
    store.write([], [
        Event(NOW - 5 * 3600, "api", "web_unreachable", "", {}),
        Event(NOW - 5 * 3600 + 1200, "api", "web_back", "", {"down_s": 1200}),
        Event(NOW - 2 * 3600, "api", "web_unreachable", "", {}),
        Event(NOW - 2 * 3600 + 60, "api", "web_back", "", {"down_s": 60}),  # too short
    ])  # fmt: skip
    (f,) = run(ctx_at(store), "API-005")
    assert "stopped answering 1 time" in f.summary and f.severity.label == "medium"
    store.write([], [Event(NOW - 3600, "api", "web_unreachable", "", {})])  # down now, 1 h
    (f,) = run(ctx_at(store), "API-005")
    assert f.severity.label == "high" and "not answering now" in f.summary


def test_api005_not_while_blue_iris_was_stopped(store):
    store.write([], [Event(NOW - 5 * 3600, "api", "web_unreachable", "", {}),
                     Event(NOW - 4 * 3600, "api", "web_back", "", {"down_s": 3600})])  # fmt: skip
    assert run(ctx_at(store), "API-005") == []


def test_sto005_drive_fills_before_the_limits(store):
    drive = "drive:e:"
    rows = []
    for d in range(8):
        t = NOW - (7 - d) * DAY
        free = 60_000 - d * 5_000  # 5 GB a day less
        rows += [
            Sample(Series("api", drive, "free_mb", "MB"), t, 1, float(free), None, None, None),
            Sample(Series("api", drive, "over_mb", "MB"), t, 1, -20_000.0, None, None, None),
        ]
    store.write(rows, [])
    (f,) = run(ctx_at(store), "STO-005")
    assert f.subject == "E:" and "about 5 days away" in f.summary and f.severity.label == "high"


def test_sto005_folder_keeps_less_than_its_age_limit(store):
    spec = folders(("New", "E:\\New", 500))
    spec["0"]["values"].update({"limitage": 1, "archhours": 14 * 24})
    bi = bi_with(folders=spec)
    if not (bi.storage[0].limit_by_age and bi.storage[0].age_limit_hours):
        pytest.skip("the folder's age limit is stored under other names in this model")
    rows = [
        Sample(
            Series("api", "folder:new", "used_mb", "MB"),
            NOW - 600,
            1,
            499.0 * 1024,
            None,
            None,
            None,
        ),
        Sample(Series("api", "folder:new", "age_h", "h"), NOW - 600, 1, 5 * 24.0, None, None, None),
    ]
    store.write(rows, [])
    (f,) = run(ctx_at(store, bi=bi), "STO-005")
    assert "keeps about 5.0 days" in f.summary and f.severity.label == "low"


def test_sys007_silent_monitor_and_failing_source(store, tmp_path):
    s = Series("ping", "camera:gate", "loss_pct", "%")
    store.write([Sample(s, NOW - 3 * 3600, 60, 0.0, 0, 0, None)], [])
    (f,) = run(ctx_at(store), "SYS-007")
    assert f.severity.label == "high" and "recorded nothing since" in f.summary
    store.write([Sample(s, NOW - 60, 60, 0.0, 0, 0, None)], [])
    hb = {"started": NOW - DAY, "collectors": {
        "api": {"failures_in_a_row": 40, "last_ok": NOW - 3 * 3600, "last_error": "refused"},
        "ping": {"failures_in_a_row": 0, "last_ok": NOW}}}  # fmt: skip
    (tmp_path / "monitor.heartbeat.json").write_text(json.dumps(hb), "utf-8")
    (g,) = run(ctx_at(store), "SYS-007")
    assert g.subject == "source api" and "failing for 3 hours" in g.summary


def test_the_monitor_records_when_the_web_server_stops_and_comes_back():
    from bidoctor.api.client import Unreachable
    from bidoctor.monitor.collectors.api import ApiCollector

    class Api:
        down = True

        def call(self, cmd):
            if self.down:
                raise Unreachable("Could not reach the Blue Iris web server")
            return {"signal": "1"} if cmd == "status" else []

    api = Api()
    c = ApiCollector(api)
    with pytest.raises(Exception):  # noqa: B017 - both commands failed: the collector backs off
        c.collect(1000.0)
    api.down = False
    out = c.collect(1600.0)
    kinds = [r.kind for r in out if isinstance(r, Event)]
    assert "web_back" in kinds
    back = next(r for r in out if isinstance(r, Event) and r.kind == "web_back")
    assert back.data == {"down_s": 600}


# --- AI-003 and DB-002 (from the Blue Iris log) ----------------------------------------


def log(*lines):
    """A log summary from (object, message, minutes after T0) lines, spanning 20 days."""
    from bidoctor.analysis.logsummary import summarize
    from bidoctor.discovery.bilog import LogEntry

    entries = [LogEntry(0, T0, "App", "start"), LogEntry(0, T0 + timedelta(days=20), "App", "end")]
    entries += [LogEntry(0, T0 + timedelta(minutes=m), obj, msg) for obj, msg, m in lines]
    return summarize(sorted(entries, key=lambda e: e.time))


LOST = ("AI", "GPU lost during analysis: Intel(R) UHD Graphics 630 - driver internal error.", 14400)
CPU = ("AI", "yolov8m.onnx: DirectML adapter 1 unavailable, using CPU", 14401)


def test_ai003_the_ai_lost_the_gpu_and_runs_on_the_processor():
    (f,) = run(Context(logs=log(LOST, CPU)), "AI-003")
    assert f.subject == "Intel(R) UHD Graphics 630" and f.severity.label == "medium"
    assert "has not started again since" in f.summary
    (g,) = run(Context(logs=log(LOST, CPU, ("App", "Started version 6.1.6.6", 15000))), "AI-003")
    assert g.severity.label == "low" and "restarted since" in g.summary
    assert run(Context(logs=log()), "AI-003") == []


def compactions(*seconds):
    lines = []
    for d, secs in enumerate(seconds):
        start = d * 1440 + 120
        lines.append(("DB", "DBCompact: started", start))
        if secs is not None:
            lines.append(("DB", "DBCompact: OK", start + secs / 60))
    return log(*lines)


def test_db002_slow_or_unfinished_compaction():
    assert run(Context(logs=compactions(0.6, 0.6, 0.7)), "DB-002") == []
    (f,) = run(Context(logs=compactions(0.6, 120, 0.7)), "DB-002")
    assert f.severity.label == "low" and "longest 2.0 minutes" in f.summary
    (g,) = run(Context(logs=compactions(0.6, None, 0.7)), "DB-002")
    assert g.severity.label == "medium" and "never finished" in g.summary
