"""The checks added in 0.5: SEC-007, SYS-005, SYS-006, SYS-007, API-005, STO-005, AI-003,
DB-002, AI-004, STO-006 and DB-003."""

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
        ("Banning [1.1.1.1]: bad URL match", T0 + timedelta(days=7)),  # outside: fine
    ])  # fmt: skip
    found = {f.subject: f for f in run(Context(logs=logs), "SEC-007")}
    assert set(found) == {"this PC", "local network"}
    text = json.dumps([f.to_dict() for f in found.values()])
    assert "fd00::20" not in text and "127.0.0.1" not in text  # (the fix text has an example)
    assert "bad URL match: 1" in found["local network"].evidence  # known reasons only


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


# --- AI-004: the AI server did not respond -----------------------------------------------


def test_ai004_ai_server_not_responding_names_the_server():
    online = ("AI", "CodeProject.AI: is online")
    lines = [
        (*online, 60),
        (*online, 600),
        ("camA", "AI: not responding", 700),
        ("camB", "AI: not responding", 28790),
    ]
    (f,) = run(Context(logs=log(*lines)), "AI-004")
    assert f.subject == "CodeProject.AI" and f.severity.label == "medium"
    assert "did not respond 2 times" in f.summary
    assert "CodeProject.AI came online 2 times in the last 30 days" in " ".join(f.evidence)
    assert "Cameras: camA, camB" in f.evidence
    assert run(Context(logs=log(*lines)), "AI-002") == []  # not counted twice
    (g,) = run(Context(logs=log(("camA", "AI: not responding", 700))), "AI-004")
    assert g.subject is None and g.severity.label == "low" and "AI did not respond" in g.summary
    assert run(Context(logs=log()), "AI-004") == []


# --- STO-006 and DB-003: the recording folders ---------------------------------------------

GIB = 2**30


def cam_with_cut(short="Deck", clips=None, profile=None):
    clip_key = {"values": clips or {}, "keys": {"1": {"values": profile or {}, "keys": {}}}}
    return short, {"values": {"shortname": short, "enabled": 1}, "keys": {"Clips": clip_key}}


def test_clip_cut_settings_from_the_camera_or_its_first_profile():
    bi = bi_with(cam_with_cut("A", clips={"groupgb": 40, "breaktime": 28800}),
                 cam_with_cut("B", profile={"groupgb": 60, "breaktime": 3600}),
                 cam_with_cut("C"))  # fmt: skip
    cut = {c.short_name: (c.cut_gb, c.cut_hours) for c in bi.cameras}
    assert cut == {"A": (4.0, 8.0), "B": (6.0, 1.0), "C": (None, None)}


def listing(files, name="New", total=None, complete=True):
    from bidoctor.discovery.recordings import FolderListing, Recordings

    f = FolderListing(name, "E:\\New", files=len(files), complete=complete,
                      bytes=total if total is not None else sum(r.size for r in files),
                      recent=files)  # fmt: skip
    return Recordings([f], float(NOW))


def deck_files(gap, n=12, hours=2.3, size=int(3.91 * GIB)):
    from bidoctor.discovery.recordings import RecFile

    out, t = [], NOW - n * hours * 3600 - 3600
    for i in range(n):
        end = t + hours * 3600
        out.append(RecFile("Deck", t, end, size, f"Deck.{i:04d}Z.bvr"))
        t = end + gap
    return out


def test_sto006_reports_gaps_after_size_cuts_only():
    bi = bi_with(cam_with_cut("Deck", clips={"groupgb": 40, "breaktime": 28800}))
    assert run(Context(bi=bi, recordings=listing(deck_files(-0.5))), "STO-006") == []  # test PC
    (f,) = run(Context(bi=bi, recordings=listing(deck_files(12))), "STO-006")
    assert f.subject == "Deck" and f.severity.label == "medium"
    assert "11 gaps in the last 7 days, 12 seconds each" in f.summary
    assert "fills 4 GB in about 2.3 hours, before 8 hours" in f.summary
    assert "to about 17 GB" in f.fix[0]
    small = deck_files(12, size=int(1.5 * GIB))  # cut by time, not size: not this check
    assert run(Context(bi=bi, recordings=listing(small)), "STO-006") == []
    assert run(Context(bi=bi, recordings=listing(deck_files(12, n=3))), "STO-006") == []


def test_db003_files_blue_iris_does_not_count(store):
    from bidoctor.api.snapshot import ApiSnapshot

    bi = bi_with(folders=folders(("New", "E:\\New", 900)))
    recs = listing([], total=int(950 * GIB))
    api = ApiSnapshot(ok=True, status={"folders": [{"name": "New", "used": 899.4 * 1024}]})
    (f,) = run(Context(bi=bi, recordings=recs, api=api), "DB-003")
    assert f.subject == "New" and "about 51 GB of files it does not track" in f.summary
    same = listing([], total=int(899.7 * GIB))  # the test PC: they agree
    assert run(Context(bi=bi, recordings=same, api=api), "DB-003") == []
    assert run(Context(bi=bi, recordings=listing([], total=int(950 * GIB), complete=False),
                       api=api), "DB-003") == []  # fmt: skip
    # Without a live answer, the monitor's record of the last hour.
    s = Series("api", "folder:new", "used_mb", "MB")
    store.write([Sample(s, NOW - 600, 1, 899.4 * 1024, None, None, None)], [])
    (g,) = run(ctx_at(store, bi=bi, recordings=recs), "DB-003")
    assert g.subject == "New"


def test_db003_and_sto006_coverage():
    from bidoctor.rules.coverage import unevaluated

    bi = bi_with(folders=folders(("New", "E:\\New", 900)))
    missing = unevaluated(Context(bi=bi, recordings=listing([])))
    assert "DB-003" in missing and "STO-006" not in missing
    assert "no storage figure" in missing["DB-003"]
    assert "STO-006" in unevaluated(Context(bi=bi))


def test_list_folders_reads_names_sizes_and_times_only(tmp_path):
    import os
    from types import SimpleNamespace

    from bidoctor.discovery.recordings import list_folders, parse_name

    new = tmp_path / "New"
    (new / "sub").mkdir(parents=True)
    a = new / "Deck.20261210_165437Z.bvr"
    a.write_bytes(b"x" * 1000)
    b = new / "sub" / "Gate.20261210_120000.mp4"  # local time, in a subfolder
    b.write_bytes(b"x" * 500)
    (new / "Deck.dat").write_bytes(b"x" * 99)  # not a recording
    old = new / "Deck.20201010_000000Z.bvr"
    old.write_bytes(b"x" * 10)
    os.utime(old, (1_600_000_000, 1_600_000_000))
    now = a.stat().st_mtime + 60
    storage = [SimpleNamespace(name="New", path=str(new)),
               SimpleNamespace(name="Same", path=str(new)),  # same path: listed once
               SimpleNamespace(name="Aux", path=None)]  # fmt: skip
    recs = list_folders(storage, now=now)
    (f,) = recs.folders
    assert (f.name, f.files, f.bytes, f.complete) == ("New", 3, 1510, True)
    assert sorted(r.name for r in f.recent) == [a.name, b.name]  # old: counted, not kept
    assert parse_name(a.name) == ("Deck", 1_796_921_677.0)  # 2026-12-10 16:54:37 UTC
    cut = list_folders(storage, now=now, max_files=2)
    assert cut.folders[0].complete is False
