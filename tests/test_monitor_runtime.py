"""The monitor runtime with fake collectors and a fake clock."""

import threading
import time

import pytest

from bidoctor.monitor.runtime import (
    BACKOFF,
    Collector,
    Monitor,
    MonitorAlreadyRunning,
    Reading,
    Snapshot,
    is_alive,
    read_heartbeat,
    settings_diff,
)
from bidoctor.monitor.store import DAY, Event, Store
from bidoctor.monitor.summary import Series

T0 = 1_795_000_000 // DAY * DAY
RTT = Series("ping", "camera:pool", "rtt_ms", "ms")


class Ticker(Collector):
    """Gives one reading per call; counts calls; remembers a position."""

    name = "ticker"
    interval = 1.0

    def __init__(self):
        self.calls = 0
        self.position = 0

    def collect(self, now):
        self.calls += 1
        self.position += 1
        return [Reading(RTT, now, 10.0 + self.calls % 2)]

    def state(self):
        return {"position": self.position}

    def restore(self, state):
        self.position = state["position"]


class Flaky(Collector):
    name = "flaky"
    interval = 1.0

    def __init__(self, fail_times):
        self.fail_times = fail_times
        self.calls = 0

    def collect(self, now):
        self.calls += 1
        if self.calls <= self.fail_times:
            raise OSError("device unreachable")
        return [Event(int(now), "flaky", "ok")]


def monitor(tmp_path, *collectors, clock=None):
    return Monitor(
        tmp_path,
        list(collectors),
        clock=clock or (lambda: T0),
        store_factory=lambda p: Store(p, free_bytes=lambda: 10 << 30),
    )


def test_readings_become_minute_samples(tmp_path):
    m = monitor(tmp_path, Ticker())
    m.open()
    for s in range(130):
        m.step(T0 + s)
    m.close(T0 + 130)
    with Store(tmp_path / "monitor.db", readonly=True) as st:
        got = st.samples("rtt_ms")
    assert [s.ts for s in got] == [T0, T0 + 60, T0 + 120]
    assert got[0].n == 60 and got[0].value == pytest.approx(10.5)
    assert got[2].n == 10  # the last, unfinished minute is written at shutdown


def test_a_failing_collector_backs_off_and_recovers(tmp_path):
    flaky, ticker = Flaky(fail_times=2), Ticker()
    m = monitor(tmp_path, flaky, ticker)
    m.open()
    m.step(T0)  # first failure
    st = m.status["flaky"]
    assert st.failures_in_a_row == 1 and st.next_run == T0 + BACKOFF[0]
    assert "device unreachable" in st.last_error
    m.step(T0 + 30)  # still waiting; the other collector keeps running
    assert flaky.calls == 1 and ticker.calls == 2
    m.step(T0 + BACKOFF[0])  # second failure: a longer wait
    assert m.status["flaky"].next_run == T0 + BACKOFF[0] + BACKOFF[1]
    m.step(T0 + BACKOFF[0] + BACKOFF[1])  # works again
    assert m.status["flaky"].failures_in_a_row == 0
    m.close(T0 + 1000)
    with Store(tmp_path / "monitor.db", readonly=True) as st:
        assert len(st.events("ok")) == 1


def test_saved_positions_survive_a_restart(tmp_path):
    t = Ticker()
    m = monitor(tmp_path, t)
    m.open()
    for s in range(5):
        m.step(T0 + s)
    m.close(T0 + 5)
    assert read_heartbeat(tmp_path)["state"]["ticker"] == {"position": 5}
    again = Ticker()
    m2 = monitor(tmp_path, again)
    m2.open()
    assert again.position == 5
    m2.close(T0 + 6)


def test_a_bad_saved_position_is_ignored(tmp_path):
    (tmp_path / "monitor.heartbeat.json").write_text('{"state": {"ticker": {"wrong": 1}}}')
    t = Ticker()
    m = monitor(tmp_path, t)
    m.open()
    assert t.position == 0 and any("saved position ignored" in n for n in m.notes)
    m.close(T0)


class SettingsSource(Collector):
    name = "settings"
    interval = 1.0

    def __init__(self, values):
        self.values = list(values)

    def collect(self, now):
        return [Snapshot("settings", self.values.pop(0), now)] if self.values else []


def test_a_settings_change_is_an_event_with_the_difference(tmp_path):
    src = SettingsSource([
        {"cameras": {"gate": {"watchdog": 10}}},
        {"cameras": {"gate": {"watchdog": 10}}},
        {"cameras": {"gate": {"watchdog": 30}, "deck": {}}},
    ])  # fmt: skip
    m = monitor(tmp_path, src)
    m.open()
    for s in range(3):
        m.step(T0 + s)
    m.close(T0 + 3)
    with Store(tmp_path / "monitor.db", readonly=True) as st:
        (e,) = st.events("settings_changed")
        assert st.info()["rows"]["snapshots"] == 2
    assert e.data["changes"] == [
        {"path": "cameras/deck", "old": None, "new": {}},
        {"path": "cameras/gate/watchdog", "old": 10, "new": 30},
    ]


def test_settings_diff_limits_its_size():
    old = {str(i): i for i in range(100)}
    new = {str(i): i + 1 for i in range(100)}
    assert len(settings_diff(old, new, limit=10)) == 10
    assert settings_diff({"a": 1}, {"a": 1}) == []


def test_threaded_run_writes_a_heartbeat_and_stops(tmp_path):
    m = Monitor(
        tmp_path,
        [Ticker()],
        store_factory=lambda p: Store(p, free_bytes=lambda: 10 << 30),
        flush_every=0.5,
    )
    runner = threading.Thread(target=m.run, kwargs={"seconds": 30})
    runner.start()
    deadline = time.time() + 20
    while time.time() < deadline and not (tmp_path / "monitor.heartbeat.json").exists():
        time.sleep(0.2)
    m.stop()
    runner.join(timeout=30)
    assert not runner.is_alive()
    hb = read_heartbeat(tmp_path)
    assert hb["collectors"]["ticker"]["runs"] >= 1
    assert hb["stopped"] == hb["updated"]
    assert not is_alive(hb, hb["updated"] + 5)
    hb["stopped"] = None
    assert is_alive(hb, hb["updated"] + 5) and not is_alive(hb, hb["updated"] + 300)
    assert is_alive(None, 0) is False


def test_only_one_monitor_runs(tmp_path):
    first = monitor(tmp_path, Ticker())
    assert first.acquire_lock()
    second = monitor(tmp_path, Ticker())
    try:
        assert not second.acquire_lock()
        with pytest.raises(MonitorAlreadyRunning):
            second.run(seconds=1)
    finally:
        first.release_lock()
    assert second.acquire_lock()  # free again once the first one stopped
    second.release_lock()
