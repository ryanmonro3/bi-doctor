"""Fewer disk writes: time-first keys (store v3), batched samples, a slower heartbeat."""

import sqlite3
from datetime import date, datetime

import pytest

from bidoctor.cli.main import main
from bidoctor.core.paths import Paths
from bidoctor.monitor import daily
from bidoctor.monitor.collectors.crashpages import SETTLE
from bidoctor.monitor.collectors.dailyreport import WAIT_FOR_SAMPLES, DailyReportCollector
from bidoctor.monitor.runtime import HEARTBEAT_EVERY, SAMPLES_EVERY, Reading, Writer, is_alive
from bidoctor.monitor.store import Event, Store
from bidoctor.monitor.summary import Sample, Series

T0 = 1_795_000_000 // 3600 * 3600
RTT = Series("ping", "camera:pool", "rtt_ms", "ms")


@pytest.fixture(autouse=True)
def isolated_home(tmp_path, monkeypatch):
    monkeypatch.setenv("BIDOCTOR_HOME", str(tmp_path))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "user"))
    return tmp_path


def new_store(path):
    return Store(path, free_bytes=lambda: 10 << 30)


def test_samples_are_written_in_batches_events_at_once(tmp_path):
    with new_store(tmp_path / "m.db") as st:
        w = Writer(st, 30, samples_every=300)
        w.last_samples = T0
        for s in range(0, 240):
            w.add([Reading(RTT, T0 + s, 10.0)])
        w.add([Event(T0 + 100, "bilog", "stream_loss", "camera:pool")])
        w.flush(T0 + 250)
        assert st.events() and st.samples("rtt_ms") == []  # minutes done, not yet written
        w.flush(T0 + 300)
        assert len(st.samples("rtt_ms")) == 4
        w.add([Reading(RTT, T0 + 310, 12.0)])
        w.flush(T0 + 320, everything=True)  # at shutdown everything goes
        assert len(st.samples("rtt_ms")) == 5


def test_first_samples_after_a_start_are_written_at_once(tmp_path):
    with new_store(tmp_path / "m.db") as st:
        w = Writer(st, 30, samples_every=300)
        w.add([Reading(RTT, T0 + 5, 10.0)])
        w.flush(T0 + 30)  # minute not finished: nothing yet
        assert st.samples("rtt_ms") == []
        w.flush(T0 + 70)
        assert len(st.samples("rtt_ms")) == 1  # written at once, not 5 minutes later
        w.add([Reading(RTT, T0 + 75, 10.0)])
        w.flush(T0 + 130)
        assert len(st.samples("rtt_ms")) == 1  # now batched


def test_store_v2_is_upgraded_to_time_first_keys(tmp_path):
    path = tmp_path / "m.db"
    with new_store(path) as st:
        st.write([Sample(RTT, T0 + 60 * i, 60, 5.0 + i) for i in range(5)])
        st.rollup(T0 + 3 * 3600)
    db = sqlite3.connect(path)
    db.executescript("""
CREATE TABLE old_samples (series_id INTEGER NOT NULL, ts INTEGER NOT NULL, n INTEGER NOT NULL,
    value REAL, min REAL, max REAL, p95 REAL, PRIMARY KEY (series_id, ts)) WITHOUT ROWID;
INSERT INTO old_samples SELECT * FROM samples;
DROP TABLE samples;
ALTER TABLE old_samples RENAME TO samples;
CREATE TABLE old_hourly (series_id INTEGER NOT NULL, ts INTEGER NOT NULL, n INTEGER NOT NULL,
    value REAL, min REAL, max REAL, p95 REAL, PRIMARY KEY (series_id, ts)) WITHOUT ROWID;
INSERT INTO old_hourly SELECT * FROM hourly;
DROP TABLE hourly;
ALTER TABLE old_hourly RENAME TO hourly;
""")
    db.execute("ALTER TABLE findings DROP COLUMN held")
    db.execute("ALTER TABLE findings DROP COLUMN last_held")
    db.execute("UPDATE meta SET value='2' WHERE key='schema_version'")
    db.commit()
    db.close()
    with new_store(path) as st:
        assert st.info()["version"] == 4
        sql = st.db.execute("SELECT sql FROM sqlite_master WHERE name='samples'").fetchone()[0]
        assert "PRIMARY KEY (ts, series_id)" in sql
        assert [s.value for s in st.samples("rtt_ms")] == [5.0, 6.0, 7.0, 8.0, 9.0]
        assert len(st.samples("rtt_ms", hourly=True)) == 1
        assert st.latest_sample_ts() == T0 + 240
        assert st.prune(1, T0 + 2 * 86400)["samples"] == 5


def test_timings_follow_the_batches():
    assert SAMPLES_EVERY == 300 and HEARTBEAT_EVERY == 60
    assert SETTLE >= SAMPLES_EVERY + 60  # a crash page waits for the last batch
    hb = {"updated": 1000.0, "stopped": None}
    assert is_alive(hb, 1000 + 2 * HEARTBEAT_EVERY) and not is_alive(hb, 1000 + 4 * HEARTBEAT_EVERY)


def test_daily_report_waits_for_the_last_batch(isolated_home):
    paths = Paths(isolated_home)
    day = date(2026, 11, 22)
    lo, hi = daily.day_bounds(day)
    with new_store(paths.data / "monitor.db") as st:
        st.write([Sample(Series("ping", "camera:pool", "loss_pct", "%"), t, 60, 0.0)
                  for t in range(lo, hi - 600, 60)])  # fmt: skip
    after = datetime(2026, 11, 23, 0, 10)
    c = DailyReportCollector(paths, {}, {}, local_now=lambda _now: after)
    assert c.collect(hi + 600) == []  # 23:50 to midnight not written yet
    (ev,) = c.collect(hi + WAIT_FOR_SAMPLES + 1)  # the monitor must have stopped: write it
    assert ev.data["date"] == "2026-11-22"


def test_note_with_a_time(isolated_home, capsys):
    assert main(["note", "--time", "2026-11-22 21:03", "Pool camera: audio off (Tapo app)"]) == 0
    with Store(isolated_home / "data" / "monitor.db", readonly=True) as st:
        (n,) = st.notes()
    assert n.ts == int(datetime(2026, 11, 22, 21, 3).timestamp())
    assert main(["note", "--time", "2999-01-01 00:00", "x"]) == 2
    assert main(["note", "--time", "soon", "x"]) == 2
