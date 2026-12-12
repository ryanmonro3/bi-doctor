"""The monitor's SQLite store and per-minute summaries."""

import sqlite3

import pytest

from bidoctor.monitor.store import (
    DAY,
    HOUR,
    SCHEMA_VERSION,
    Event,
    Store,
    StoreError,
    StoreTooNew,
)
from bidoctor.monitor.summary import MinuteSummarizer, Sample, Series, percentile, summarize

T0 = 1_795_000_000 // DAY * DAY  # a UTC midnight
PING = Series("ping", "camera:pool", "rtt_ms", "ms")
LOSS = Series("ping", "camera:pool", "loss_pct", "%")
DECK = Series("ping", "camera:deck", "rtt_ms", "ms")


@pytest.fixture
def store(tmp_path):
    s = Store(tmp_path / "monitor.db", free_bytes=lambda: 10 << 30)
    yield s
    s.close()


# --- summaries -------------------------------------------------------------------


def test_percentile_is_nearest_rank():
    assert percentile([], 95) is None
    assert percentile([5.0], 95) == 5.0
    assert percentile(list(range(1, 101)), 95) == 95
    assert percentile(list(range(1, 21)), 95) == 19
    assert percentile([1, 2, 3, 4], 50) == 2


def test_summarizer_flushes_only_finished_minutes():
    m = MinuteSummarizer()
    for sec in range(60):
        m.add(PING, T0 + sec, 10 + sec % 3)
    m.add(PING, T0 + 61, 99)  # next minute
    assert m.flush(T0 + 59) == []  # the first minute has not ended
    (s,) = m.flush(T0 + 60)
    assert (s.ts, s.n, s.min, s.max) == (T0, 60, 10, 12)
    assert s.value == pytest.approx(11.0)
    assert len(m) == 1  # the second minute is still open
    (last,) = m.flush(T0, everything=True)  # at shutdown
    assert last.ts == T0 + 60 and last.value == 99


def test_summarize_empty_minute():
    assert summarize(PING, T0, []) == Sample(PING, T0, 0, None)


# --- writing and reading -----------------------------------------------------------


def test_samples_round_trip_and_series_are_stored_once(store, tmp_path):
    store.write([summarize(PING, T0 + 60 * i, [10.0, 20.0]) for i in range(3)])
    store.write([summarize(DECK, T0, [5.0]), summarize(LOSS, T0, [0.0])])
    store.write([summarize(PING, T0, [30.0])])  # the same minute again replaces it
    got = store.samples("rtt_ms", "camera:pool")
    assert [(s.ts, s.value) for s in got] == [(T0, 30.0), (T0 + 60, 15.0), (T0 + 120, 15.0)]
    assert got[0].series == PING
    assert [s.series.subject_key for s in store.samples("rtt_ms")] == ["camera:deck"] + [
        "camera:pool"
    ] * 3
    assert len(store.samples("rtt_ms", since=T0 + 60, until=T0 + 120)) == 1
    assert store.info()["rows"]["series"] == 3

    with Store(tmp_path / "monitor.db", readonly=True) as ro:
        assert len(ro.samples("rtt_ms", "camera:pool")) == 3
        with pytest.raises(StoreError, match="read-only"):
            ro.write([summarize(PING, T0, [1.0])])
        with pytest.raises(sqlite3.OperationalError):  # the file itself is read-only too
            ro.db.execute("DELETE FROM samples")


def test_events_notes_and_filters(store):
    store.write(
        events=[
            Event(
                T0 + 5, "bilog", "stream_loss", "camera:gate", {"line": "Signal: main stream loss"}
            ),
            Event(T0 + 9, "winevents", "crash", "", {"signature": "BlueIris.exe+0xd36ab2"}),
        ]
    )
    store.add_note("moved the access point", T0 + 7)
    assert [e.kind for e in store.events()] == ["stream_loss", "crash"]
    (crash,) = store.events("crash")
    assert crash.data == {"signature": "BlueIris.exe+0xd36ab2"}
    assert [e.kind for e in store.events(subject_key="camera:gate")] == ["stream_loss"]
    assert store.events(since=T0 + 6, until=T0 + 9) == []
    assert [n.text for n in store.notes(T0, T0 + 10)] == ["moved the access point"]


def test_snapshots_store_only_changes_and_keep_30(store):
    assert store.snapshot("settings", {"a": 1}, T0)
    assert not store.snapshot("settings", {"a": 1}, T0 + 1)  # unchanged
    assert store.snapshot("settings", {"a": 2}, T0 + 2)
    assert store.latest_snapshot("settings") == (T0 + 2, {"a": 2})
    for i in range(40):
        store.snapshot("settings", {"a": 100 + i}, T0 + 10 + i)
    assert store.info()["rows"]["snapshots"] == 30
    assert store.latest_snapshot("nothing") is None


def test_low_disk_space_keeps_events_and_drops_samples(tmp_path):
    with Store(tmp_path / "m.db", free_bytes=lambda: 100 << 20) as s:
        stored = s.write([summarize(PING, T0, [1.0])], [Event(T0, "bilog", "crash")])
        assert stored == 0
        assert s.samples("rtt_ms") == [] and len(s.events("crash")) == 1
        assert any("measurements paused" in w for w in s.warnings)


# --- hourly summaries and retention ------------------------------------------------


def test_rollup_makes_exact_hourly_summaries(store):
    minutes = [summarize(PING, T0 + 60 * i, [float(i), float(i) + 2]) for i in range(60)]
    minutes += [summarize(PING, T0 + HOUR + 60 * i, [100.0]) for i in range(10)]
    store.write(minutes)
    assert store.rollup(now=T0 + HOUR + 60) == 0  # the first hour only just ended
    assert store.rollup(now=T0 + HOUR + 300) == 1
    (h,) = store.samples("rtt_ms", hourly=True)
    assert (h.ts, h.n, h.min, h.max) == (T0, 120, 0.0, 61.0)
    assert h.value == pytest.approx(30.5)  # weighted mean of every value
    assert store.rollup(now=T0 + HOUR + 300) == 0  # idempotent
    assert store.rollup(now=T0 + 2 * HOUR + 300) == 1
    assert len(store.samples("rtt_ms", hourly=True)) == 2


def test_prune_keeps_each_table_for_its_own_time(store):
    now = T0 + 400 * DAY
    store.write(
        [summarize(PING, now - 31 * DAY, [1.0]), summarize(PING, now - 29 * DAY, [1.0])],
        [Event(now - 366 * DAY, "x", "old"), Event(now - 300 * DAY, "x", "kept")],
    )
    store.db.execute(
        "INSERT INTO hourly (series_id, ts, n, value) VALUES (1, ?, 1, 1), (1, ?, 1, 1)",
        (now - 366 * DAY, now - 300 * DAY),
    )
    store.add_note("old note", now - 400 * DAY)
    deleted = store.prune(retention_days=30, now=now)
    assert deleted == {"samples": 1, "hourly": 1, "events": 1, "notes": 1}
    assert [s.ts for s in store.samples("rtt_ms")] == [now - 29 * DAY]
    assert [e.kind for e in store.events()] == ["kept"]


def test_rows_stay_small_enough_for_the_storage_budget(tmp_path):
    # docs/design/0.2-monitor.md D2: about 55 bytes a row; the budget assumes at most 80.
    # tools/monitor_size.py measures a full day (58 bytes a row as written).
    series = [
        Series("ping", f"camera:cam{i}", m) for i in range(10) for m in ("rtt_ms", "loss_pct")
    ]
    series += [Series("api", f"camera:cam{i}", m) for i in range(8) for m in ("fps", "bps", "bps2")]
    path = tmp_path / "m.db"
    with Store(path, free_bytes=lambda: 10 << 30) as s:
        rows = 0
        for m in range(6 * 60):
            rows += s.write([summarize(x, T0 + 60 * m, [1.5, 2.5, 99.25]) for x in series])
        s.checkpoint()
    assert path.stat().st_size / rows < 80


# --- damaged and newer files ---------------------------------------------------------


def test_a_damaged_file_is_moved_aside(tmp_path):
    path = tmp_path / "monitor.db"
    path.write_bytes(b"this is not a database" * 100)
    with Store(path, free_bytes=lambda: 10 << 30) as s:
        assert any("damaged" in w for w in s.warnings)
        s.write([summarize(PING, T0, [1.0])])
        assert len(s.samples("rtt_ms")) == 1
    assert len(list(tmp_path.glob("monitor.db.bad-*"))) == 1


def test_a_database_that_is_not_a_store_is_moved_aside(tmp_path):
    path = tmp_path / "monitor.db"
    with sqlite3.connect(path) as db:
        db.execute("CREATE TABLE other (x)")
    db.close()
    with Store(path) as s:
        assert any("not a bi-doctor store" in w for w in s.warnings)


def test_a_newer_store_is_never_written(tmp_path):
    path = tmp_path / "monitor.db"
    with Store(path) as s:
        s.db.execute(
            "UPDATE meta SET value=? WHERE key='schema_version'", (str(SCHEMA_VERSION + 1),)
        )
        s.db.commit()
    before = path.read_bytes()
    with pytest.raises(StoreTooNew, match="newer bi-doctor"):
        Store(path)
    with pytest.raises(StoreTooNew):
        Store(path, readonly=True)
    assert path.read_bytes() == before


def test_read_only_needs_an_existing_store(tmp_path):
    with pytest.raises(StoreError, match="does not exist"):
        Store(tmp_path / "missing.db", readonly=True)


def test_only_the_monitor_reads_the_whole_file_when_opening(tmp_path, monkeypatch):
    import bidoctor.monitor.store as store_mod

    path = tmp_path / "monitor.db"
    with Store(path) as s:
        s.write([summarize(PING, T0, [1.0])])
    checks = []
    real = store_mod.Store._check

    def spy(db, full=True):
        checks.append(full)
        return real(db, full=full)

    monkeypatch.setattr(store_mod.Store, "_check", staticmethod(spy))
    with Store(path, readonly=True) as r:
        assert len(r.samples("rtt_ms")) == 1
    with Store(path):
        pass
    assert checks == [False, True]  # the reader skips quick_check; the monitor runs it


def test_a_reader_gets_a_message_not_a_traceback_for_a_damaged_file(tmp_path):
    path = tmp_path / "monitor.db"
    path.write_bytes(b"this is not a database" * 100)
    with pytest.raises(StoreError):
        Store(path, readonly=True)
    assert not list(tmp_path.glob("monitor.db.bad-*"))  # readers never move it
