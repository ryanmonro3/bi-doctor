"""Crash pages, their retention, the collector that writes them, notes and report crash."""

import json
import os
import time
from datetime import datetime

import pytest

from bidoctor.cli.main import main
from bidoctor.core.paths import Paths
from bidoctor.monitor import incidents
from bidoctor.monitor.collectors.crashpages import SETTLE, CrashPagesCollector
from bidoctor.monitor.store import DAY, Event, Store
from bidoctor.monitor.summary import Sample, Series
from bidoctor.report.crash_html import render

T = 1_795_000_000 // 60 * 60 + 20  # a crash 20 s into a minute
NAMES = {"camera:gate": "Front <Gate>", "camera:pool": "Pool Cam"}


@pytest.fixture(autouse=True)
def isolated_home(tmp_path, monkeypatch):
    monkeypatch.setenv("BIDOCTOR_HOME", str(tmp_path))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "user"))
    return tmp_path


def crash_event(ts=T):
    data = {
        "signature": "BlueIris.exe+0xd36ab2 (c0000005)",
        "version": "6.0.9.17",
        "uptime_s": 7380,
    }
    return Event(ts, "winevents", "crash", "", data)


def fill(st, ts=T):
    samples = []
    for m in range(-31, 6):
        t = (ts // 60 + m) * 60
        samples.append(Sample(Series("ping", "camera:gate", "loss_pct", "%"), t, 60,
                              50.0 if m == -1 else 0.0, 0, 100, 100))  # fmt: skip
        samples.append(Sample(Series("api", "camera:gate", "fps", "fps"), t, 4, 15.0, 14, 15, 15))
        samples.append(Sample(Series("perf", "process:blueiris", "private_mb", "MB"), t, 4, 8000.0))
    samples.append(Sample(Series("ping", "camera:gate", "loss_pct", "%"), ts - 7200, 60, 100.0))
    events = [
        crash_event(ts),
        Event(ts - 12, "bilog", "stream_loss", "camera:gate", {"line": "Signal: main stream loss"}),
        Event(ts - 400, "bilog", "stream_loss", "camera:pool", {"line": "Signal: no signal"}),
        Event(ts - 200, "bilog", "reconnected", "camera:pool", {}),
        Event(ts - 30, "bilog", "ai_check", "camera:pool", {"ms": 1900, "found": True}),
        Event(ts - 100, "winevents", "display_reset", "", {}),
        Event(ts - 45, "api", "no_signal_count", "camera:deck", {"count": 3, "added": 1}),
        Event(ts - 600, "settings", "settings_changed", "", {"changes": [{"path": "a/b"}]}),
        Event(ts - 5, "findings", "finding_opened", "STB-001", {}),
        Event(ts - 4000, "bilog", "stream_loss", "camera:gate", {}),  # before the window
        Event(ts + 60, "bilog", "bi_started", "", {"version": "6.0.9.17"}),
    ]
    st.write(samples, events)
    st.add_note("moved the access point", ts - 900)


@pytest.fixture
def store(tmp_path):
    with Store(tmp_path / "data" / "monitor.db", free_bytes=lambda: 10 << 30) as st:
        yield st


def test_build_crash_page(store):
    fill(store)
    (crash,) = incidents.unplanned_crashes(store, T - 10, T + 10)
    d = incidents.build_crash(store, crash, NAMES)
    assert d["schema"] == "bi-doctor/crash" and d["schema_version"] == 1
    assert d["crash"]["signature"].startswith("BlueIris.exe+0xd36ab2")
    assert d["crash"]["during_shutdown"] is False
    jb = d["just_before"]
    assert jb["headline"][0] == "Front <Gate> lost its stream 12 s before the crash."
    assert "Windows reported display reset 100 s before." in jb["headline"]
    assert "Settings changed 10 min before the crash." in jb["headline"]
    assert [c["name"] for c in jb["cameras"]] == ["Front <Gate>", "deck", "Pool Cam"]
    assert "deck lost its stream 45 s before the crash." in jb["headline"]
    pool = jb["cameras"][2]
    assert (pool["last_stream_loss_s"], pool["last_reconnect_s"]) == (400, 200)
    assert jb["last_ai_check"] == {"name": "Pool Cam", "seconds_before": 30, "ms": 1900}
    kinds = [e["kind"] for e in d["events"]]
    assert "finding_opened" not in kinds and "crash" not in kinds and "bi_started" in kinds
    assert all(T - incidents.BEFORE <= e["ts"] <= T + incidents.AFTER for e in d["events"])
    assert d["notes"] == [{"ts": T - 900, "offset_s": -900, "text": "moved the access point"}]
    labels = {(s["label"], s["name"]) for s in d["series"]}
    assert ("Ping loss", "Front <Gate>") in labels and ("Blue Iris memory", "blueiris") in labels
    loss = next(s for s in d["series"] if s["metric"] == "loss_pct")
    assert all(p[0] >= T - incidents.BEFORE - 60 for p in loss["points"])  # not 2 h before


def test_quiet_crash_says_so(store):
    store.write(events=[crash_event()])
    d = incidents.build_crash(store, crash_event(), {})
    assert d["just_before"]["headline"][0].startswith("Nothing recorded in the minute before")
    html = render(d)
    assert "no measurements for this time" in html and "No events in this window" in html


def test_crash_during_a_restart_is_not_unplanned(store):
    store.write(events=[crash_event(), Event(T + 30, "winevents", "planned_shutdown", "", {})])
    assert incidents.unplanned_crashes(store, T - 10, T + 10) == []
    assert incidents.build_crash(store, crash_event(), {})["crash"]["during_shutdown"]
    assert "shutting down or restarting" in render(incidents.build_crash(store, crash_event()))


def test_write_crash_escapes_names(store, tmp_path):
    fill(store)
    page = incidents.write_crash(incidents.build_crash(store, crash_event(), NAMES), tmp_path)
    assert page.parent.name == datetime.fromtimestamp(T).strftime("%Y%m%d-%H%M%S")
    html = page.read_text(encoding="utf-8")
    assert "Front &lt;Gate&gt;" in html and "<Gate>" not in html
    assert "−0:12" in html and "<svg" in html and "moved the access point" in html
    assert json.loads((page.parent / "crash.json").read_text())["crash"]["ts"] == T


def test_prune_keeps_a_year_and_500(tmp_path):
    root = tmp_path / "crashes"
    now = time.time()
    for i in range(5):
        (root / incidents.folder_name(int(now) - i * 3600)).mkdir(parents=True)
    (root / incidents.folder_name(int(now) - 400 * DAY)).mkdir()
    (root / "keep-me").mkdir()
    assert incidents.prune(tmp_path, now, keep=3) == 3
    assert len([d for d in root.iterdir() if d.name[0].isdigit()]) == 3
    assert (root / "keep-me").exists()


def test_collector_writes_each_page_once(isolated_home):
    paths = Paths(isolated_home)
    now = T + incidents.AFTER + SETTLE + 10
    with Store(paths.data / "monitor.db", free_bytes=lambda: 10 << 30) as st:
        fill(st)
        st.write(events=[crash_event(now - 30)])  # too recent: its 5 minutes after are not in
    c = CrashPagesCollector(paths, NAMES)
    (ev,) = c.collect(now)
    assert ev.kind == "crash_page" and ev.data["crash_ts"] == T
    assert (paths.reports / "crashes" / ev.data["folder"] / "crash.html").exists()
    assert c.collect(now + 60) == []
    c2 = CrashPagesCollector(paths, NAMES)
    c2.restore(c.state())
    assert c2.collect(now + 60) == []
    later = c2.collect(now + incidents.AFTER + SETTLE)
    assert [e.data["crash_ts"] for e in later] == [now - 30]


# --- CLI -------------------------------------------------------------------------


def test_note_from_arguments_and_prompt(isolated_home, monkeypatch, capsys):
    assert main(["note", "moved", "the", "AP"]) == 0
    assert "Note saved" in capsys.readouterr().out
    monkeypatch.setattr("builtins.input", lambda _p="": "")
    assert main(["note"]) == 1
    monkeypatch.setattr("builtins.input", lambda _p="": "new PoE switch")
    assert main(["note"]) == 0
    with Store(isolated_home / "data" / "monitor.db", readonly=True) as st:
        assert [n.text for n in st.notes()] == ["moved the AP", "new PoE switch"]
    assert main(["note", "x" * 1001]) == 1


def test_report_crash(isolated_home, capsys, monkeypatch):
    monkeypatch.setattr("bidoctor.cli.incident_cmd._names", lambda: NAMES)
    assert main(["report", "crash", "--no-open"]) == 1  # no store yet
    with Store(isolated_home / "data" / "monitor.db", free_bytes=lambda: 10 << 30) as st:
        st.write(events=[Event(T - 10 * DAY, "winevents", "planned_shutdown", "", {})])
    assert main(["report", "crash", "--no-open"]) == 1
    assert "not recorded a Blue Iris crash" in capsys.readouterr().out
    with Store(isolated_home / "data" / "monitor.db", free_bytes=lambda: 10 << 30) as st:
        fill(st)
    assert main(["report", "crash", "--no-open"]) == 0
    out = capsys.readouterr().out
    assert "crash.html" in out
    when = datetime.fromtimestamp(T + 600).strftime("%Y-%m-%d %H:%M")
    assert main(["report", "crash", "--time", when, "--no-open"]) == 0
    far = datetime.fromtimestamp(T + 3 * 3600).strftime("%Y-%m-%d %H:%M")
    assert main(["report", "crash", "--time", far, "--no-open"]) == 1
    assert main(["report", "crash", "--time", "yesterday", "--no-open"]) == 2
    assert os.listdir(isolated_home / "reports" / "crashes")
