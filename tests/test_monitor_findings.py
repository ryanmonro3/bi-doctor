"""Findings over time: the findings table, the 15-minute checks and their inputs."""

import json
import sqlite3
import time
from types import SimpleNamespace

import pytest

from bidoctor.cli.main import main
from bidoctor.core.paths import Paths
from bidoctor.monitor.collectors.api import DOWN_AFTER, ApiCollector
from bidoctor.monitor.collectors.findings import (
    API_MAX_AGE,
    FIRST_DELAY,
    FindingsCollector,
    probes_from_store,
)
from bidoctor.monitor.collectors.network import Device
from bidoctor.monitor.runtime import Collector, FindingsUpdate, Monitor
from bidoctor.monitor.store import DAY, SCHEMA_VERSION, Store
from bidoctor.monitor.summary import Sample, Series

T0 = 1_795_000_000 // 60 * 60


@pytest.fixture(autouse=True)
def isolated_home(tmp_path, monkeypatch):
    monkeypatch.setenv("BIDOCTOR_HOME", str(tmp_path))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "user"))
    return tmp_path


def new_store(path):
    return Store(path, free_bytes=lambda: 10 << 30)


def finding(key="STB-001@camera:gate", severity="high", muted=False, title="Stream drops"):
    return {"key": key, "rule_id": key.split("@")[0], "subject": "Gate", "title": title,
            "severity": severity, "muted": muted, "muted_until": None}  # fmt: skip


# --- the findings table -------------------------------------------------------


def test_open_still_open_resolved_and_reopened(tmp_path):
    with new_store(tmp_path / "m.db") as st:
        assert st.update_findings([finding()], T0) == {"opened": ["STB-001@camera:gate"],
                                                       "resolved": []}  # fmt: skip
        st.update_findings([finding(severity="medium")], T0 + 900)
        (f,) = st.findings("open")
        assert (f.first_seen, f.last_seen, f.severity) == (T0, T0 + 900, "medium")

        st.update_findings([], T0 + 900 + DAY - 1)  # not seen, but not for 24 hours yet
        assert st.findings("open")
        out = st.update_findings([], T0 + 900 + DAY)
        assert out["resolved"] == ["STB-001@camera:gate"]
        (f,) = st.findings("resolved")
        assert f.resolved_at == T0 + 900 + DAY

        later = T0 + 3 * DAY
        assert st.update_findings([finding()], later)["opened"] == ["STB-001@camera:gate"]
        (f,) = st.findings("open")
        assert (f.first_seen, f.times_opened, f.resolved_at) == (later, 2, None)
        kinds = [e.kind for e in st.events() if e.source == "findings"]
        assert kinds == ["finding_opened", "finding_resolved", "finding_opened"]


def test_muted_findings_are_tracked_with_their_flag(tmp_path):
    with new_store(tmp_path / "m.db") as st:
        st.update_findings([finding(muted=True), finding("NET-003@device:router")], T0)
        by_key = {f.key: f for f in st.findings()}
        assert by_key["STB-001@camera:gate"].muted
        assert not by_key["NET-003@device:router"].muted
        assert st.info()["rows"]["findings"] == 2


def test_version_1_store_is_upgraded(tmp_path):
    path = tmp_path / "m.db"
    new_store(path).close()
    db = sqlite3.connect(path)
    for col in ("subject", "title", "muted", "resolved_at", "times_opened", "held", "last_held"):
        db.execute(f"ALTER TABLE findings DROP COLUMN {col}")
    db.execute("UPDATE meta SET value='1' WHERE key='schema_version'")
    db.commit()
    db.close()
    with pytest.raises(Exception, match="older store version"):
        Store(path, readonly=True)
    with new_store(path) as st:
        assert st.info()["version"] == SCHEMA_VERSION == 4
        st.update_findings([finding()], T0)
        assert st.findings()[0].title == "Stream drops"


# --- probes from the store ----------------------------------------------------


def test_probes_from_store(tmp_path):
    with new_store(tmp_path / "m.db") as st:
        key = "camera:pool"
        st.write(
            [
                Sample(Series("ping", key, "loss_pct", "%"), T0, 60, 10.0, 0, 100, 100),
                Sample(Series("ping", key, "loss_pct", "%"), T0 + 60, 60, 0.0, 0, 0, 0),
                Sample(Series("ping", key, "rtt_ms", "ms"), T0, 54, 20.0, 5, 80, 50),
                Sample(Series("ping", key, "rtt_ms", "ms"), T0 + 60, 60, 20.0, 5, 30, 25),
                Sample(Series("port", key, "port_ok_pct", "%"), T0, 6, 50.0, 0, 100, 100),
                Sample(Series("ping", key, "loss_pct", "%"), T0 - 3600, 60, 100.0),  # too old
            ]
        )
        devices = [Device(key, "192.0.2.5", 554), Device("device:router", "192.0.2.1")]
        (p,) = probes_from_store(st, devices, {key: "Pool Cam"}, T0, T0 + 900)
    assert (p.name, p.address, p.port) == ("Pool Cam", "192.0.2.5", 554)
    assert (p.sent, p.received, p.loss_pct) == (120, 114, 5.0)
    assert len(p.rtts) == 114 and max(p.rtts) == 80 and p.median_ms == 20
    assert 25 <= p.percentile(95) <= 50
    assert (p.port_ok, p.port_checks) == (3, 6)


# --- the 15-minute checks ------------------------------------------------------


class FakeFinding:
    def __init__(self, d):
        self.d = d

    def to_dict(self):
        return self.d


class FakeScan:
    def __init__(self):
        self.inputs = None

    def __call__(self, inputs, *, paths, write_report):
        assert write_report is False
        self.inputs = inputs
        self.had_store = inputs.store is not None and inputs.store.readonly
        from bidoctor.rules.engine import Context

        return SimpleNamespace(
            context=Context(),
            findings=[FakeFinding(finding())],
            errors=[SimpleNamespace(rule_id="X-1", error="boom")],
        )


def test_findings_collector_uses_the_store_and_the_api_poll(isolated_home):
    paths = Paths(isolated_home)
    paths.data.mkdir(parents=True)
    new_store(paths.data / "monitor.db").close()
    api = SimpleNamespace(snapshot="SNAP", snapshot_ts=T0 - 10)
    scan = FakeScan()
    c = FindingsCollector(paths, [Device("camera:pool", "192.0.2.5")], {}, api, scan=scan)
    assert c.first_delay == FIRST_DELAY and c.interval == 900
    (update,) = c.collect(T0)
    assert isinstance(update, FindingsUpdate) and update.findings == [finding()]
    assert scan.inputs.api == "SNAP" and scan.inputs.use_api is False and scan.had_store
    assert scan.inputs.probes == []  # no ping data yet
    assert c.state()["last"]["rule_errors"] == ["X-1: boom"]

    api.snapshot_ts = T0 - API_MAX_AGE - 1  # the api has not answered for a while
    c.collect(T0)
    assert scan.inputs.api is None


class Once(Collector):
    name = "once"
    interval = 10_000.0
    first_delay = 100.0

    def collect(self, now):
        return [FindingsUpdate(now, [finding()])]


def test_writer_stores_findings_and_first_delay_is_kept(tmp_path):
    m = Monitor(tmp_path, [Once()], clock=lambda: T0, store_factory=new_store)
    m.open()
    try:
        m.step(T0)
        assert m.status["once"].runs == 0
        m.step(T0 + 100)
        assert m.status["once"].runs == 1
        assert [f.key for f in m.writer.store.findings("open")] == ["STB-001@camera:gate"]
    finally:
        m.close()


# --- the api collector's snapshot -------------------------------------------------


def cam(name, ok=True):
    return {"optionValue": name, "optionDisplay": name.title(), "isEnabled": True,
            "isOnline": ok, "isNoSignal": not ok, "isPaused": False, "FPS": 15.0 if ok else 0,
            "nNoSignal": 0}  # fmt: skip


class FakeApi:
    def __init__(self):
        self.cams = [cam("gate")]
        self.session = SimpleNamespace(admin=False, data={"version": "6.0.9.17"})

    def call(self, cmd):
        return self.cams if cmd == "camlist" else {"cpu": 30, "profile": 1, "uptime": "1:00"}


def test_api_snapshot_hides_a_short_reconnect():
    api = FakeApi()
    clock = [0.0]
    c = ApiCollector(api, clock=lambda: clock[0])

    def collect(now):
        clock[0] = now
        c.collect(now)

    collect(1000)
    snap = c.snapshot
    assert snap.ok and snap.admin is False and snap.server_version == "6.0.9.17"
    assert snap.status == {"cpu": 30, "profile": 1, "uptime": "1:00"} and c.snapshot_ts == 1000
    api.cams = [cam("gate", ok=False)]
    collect(1015)
    assert c.snapshot.camera("gate").no_signal is False  # reconnecting: shown as last seen
    for t in range(1030, int(1015 + DOWN_AFTER) + 1, 15):
        collect(t)
    assert c.snapshot.camera("gate").no_signal is True  # down for a minute: shown down


# --- monitor status ---------------------------------------------------------------


def test_status_lists_open_findings(capsys, isolated_home, monkeypatch):
    from bidoctor.monitor import task

    monkeypatch.setattr(task, "is_installed", lambda: True)
    data = isolated_home / "data"
    data.mkdir()
    now = time.time()
    with new_store(data / "monitor.db") as st:
        router = finding("NET-003@device:router", "low", muted=True, title="Router latency")
        st.update_findings([finding(), router], int(now) - 3600)
        st.update_findings([finding()], int(now) - 60)
        st.update_findings([finding("OLD-1@x", title="Gone")], int(now) - 3 * DAY)
        st.update_findings([finding()], int(now) - 30)  # resolves OLD-1
    beat = {"pid": 7, "started": now - 7200, "updated": now, "stopped": None, "collectors": {}}
    (data / "monitor.heartbeat.json").write_text(json.dumps(beat))
    assert main(["monitor", "status"]) == 0
    out = capsys.readouterr().out
    assert "Open findings (2, 1 muted):" in out
    assert out.index("Stream drops (Gate)") < out.index("Router latency (Gate) [muted]")
    assert "first seen" in out and "last seen" in out
    assert "Resolved in the last 7 days: 1" in out and "Gone (Gate), resolved" in out
    assert main(["monitor", "status", "--json"]) == 0
    assert len(json.loads(capsys.readouterr().out)["findings"]) == 3


def test_the_checks_are_asked_what_they_could_not_see_while_the_store_is_open(isolated_home):
    """Coverage reads the store (the monitor's history): asked after the store was closed,
    every check that needs it came back "not checked" and its findings were held open."""
    from bidoctor.monitor.summary import Sample, Series
    from bidoctor.rules.engine import Context

    paths = Paths(isolated_home)
    paths.data.mkdir(parents=True)
    st = new_store(paths.data / "monitor.db")
    st.write(
        [Sample(Series("ping", "camera:pool", "loss_pct", "%"), T0 - 60, 60, 0.0, 0, 0, 0)], []
    )
    st.close()

    def scan(inputs, *, paths, write_report):
        return SimpleNamespace(context=Context(store=inputs.store), findings=[], errors=[])

    c = FindingsCollector(paths, [], {}, None, scan=scan)
    (update,) = c.collect(T0)
    assert "SYS-007" not in update.held_rules  # the monitor has data: SYS-007 could look
    assert "SYS-007" not in c.state()["last"]["not_evaluated"]


def test_the_windows_settings_are_read_once_an_hour_and_the_cache_is_kept(isolated_home):
    from bidoctor.monitor.collectors.findings import SYSINFO_EVERY
    from bidoctor.rules.engine import Context

    paths = Paths(isolated_home)
    paths.data.mkdir(parents=True)
    new_store(paths.data / "monitor.db").close()
    seen = []

    def scan(inputs, *, paths, write_report):
        seen.append((inputs.sysinfo, inputs.cache))
        return SimpleNamespace(context=Context(sysinfo={"os": 1}), findings=[], errors=[])

    c = FindingsCollector(paths, [], {}, None, scan=scan)
    c.collect(T0)
    c.collect(T0 + 900)
    c.collect(T0 + SYSINFO_EVERY + 1)
    assert seen[0][0] is None  # the first run collects them
    assert seen[1][0] == {"os": 1}  # the next ones reuse them
    assert seen[2][0] is None  # and an hour later they are read again
    assert seen[0][1] is seen[1][1] is seen[2][1]  # one cache for the checks' reads
