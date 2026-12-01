"""API-002 against the camera's usual frame rate from the monitor's history, not Blue
Iris's max frame rate (the highest rate it has ever seen, which it never lowers)."""

from dataclasses import replace
from datetime import UTC, datetime

import pytest

from bidoctor.api.snapshot import ApiSnapshot, CameraState
from bidoctor.core.probe import ProbeResult
from bidoctor.discovery import model
from bidoctor.monitor.store import Store
from bidoctor.monitor.summary import Sample, Series
from bidoctor.rules.api import USUAL_MIN_MINUTES, fps_history
from bidoctor.rules.engine import Context, run_rules

NOW = 1_795_900_000 // 60 * 60  # a whole minute
CLEAN = ProbeResult("Cam1", "192.0.2.10", 554, 60, 60, [5.0] * 60)
BAD = ProbeResult("Cam1", "192.0.2.10", 554, 60, 45, [400.0] * 45)


def bi():
    cam = {"values": {"shortname": "cam1", "enabled": 1, "interval": 333334}, "keys": {}}
    b = model.from_tree({"values": {}, "keys": {"Cameras": {"values": {}, "keys": {"cam1": cam}}}})
    assert b.cameras[0].expected_fps == 30.0  # Blue Iris once saw 30 fps
    return b


def snap(fps):
    live = CameraState("cam1", "Cam1", True, True, False, False, fps, 0, None)
    return ApiSnapshot(ok=True, commands={"camlist": "ok"}, cameras=[live])


@pytest.fixture
def store(tmp_path):
    with Store(tmp_path / "monitor.db", free_bytes=lambda: 10 << 30) as st:
        yield st


def fill(st, usual, minutes, recent=None, recent_minutes=15):
    """Per-minute fps samples ending at NOW: ``usual``, then ``recent`` for the last minutes."""
    series = Series("api", "camera:cam1", "fps", "fps")
    rows = []
    for i in range(minutes):
        ts = NOW - (minutes - 1 - i) * 60
        v = recent if recent is not None and i >= minutes - recent_minutes else usual
        rows.append(Sample(series, ts, 4, v, v, v, v))
    st.write(rows)


def api002(st, fps, probe=CLEAN, now=NOW):
    b = bi()
    probe = replace(probe, name=b.cameras[0].name)
    ctx = Context(bi=b, api=snap(fps), probes=[probe], store=st,
                  now=datetime.fromtimestamp(now + 30, UTC))  # fmt: skip
    return run_rules(ctx, only=["API-002"])[0]


def test_a_camera_steady_at_its_usual_rate_is_fine(store):
    # Seen live: wired cameras set to 15 fps, steady at 15, while Blue Iris's max frame
    # rate says 30. They were reported as "fewer frames than Blue Iris has seen".
    fill(store, 15.0, 24 * 60)
    assert api002(store, 15.0) == []
    assert api002(store, 15.0, probe=BAD) == []  # a poor link alone is NET-003's finding


def test_fewer_frames_than_usual_on_a_good_link_is_low(store):
    fill(store, 15.0, 24 * 60, recent=6.0)
    (f,) = api002(store, 6.0)
    assert f.severity.label == "low" and f.title == "Camera sends fewer frames than usual"
    text = " ".join(f.evidence)
    assert "now 6 fps (median of the last 15 minutes), usually 15 fps" in text
    assert "max frame rate 30 fps" in text


def test_fewer_frames_than_usual_on_a_poor_link_is_losing_frames(store):
    fill(store, 15.0, 24 * 60, recent=6.0)
    (f,) = api002(store, 6.0, probe=BAD)
    assert f.severity.label == "medium" and f.title == "Camera is losing frames"
    assert "usually sends" in f.summary


def test_now_is_the_median_of_the_last_minutes_not_one_poll(store):
    fill(store, 15.0, 24 * 60)
    assert api002(store, 2.0) == []  # one low poll; the last 15 minutes were 15 fps


def test_too_little_history_falls_back_to_the_max_frame_rate(store):
    fill(store, 15.0, USUAL_MIN_MINUTES - 1)
    assert fps_history(Context(bi=bi(), store=store), bi().cameras[0]) is None
    assert api002(store, 15.0) == []  # steady, link fine: not reported without history
    (f,) = api002(store, 15.0, probe=BAD)  # below the max and a poor link: medium
    assert f.severity.label == "medium"
    assert any("No frame-rate history" in e for e in f.evidence)


def test_old_history_uses_the_live_rate_for_now(store):
    fill(store, 15.0, 24 * 60, recent=3.0)
    later = NOW + 3 * 3600  # the monitor stopped 3 hours ago
    (f,) = api002(store, 6.0, now=later)
    assert "now 6 fps (live)" in " ".join(f.evidence)
    assert api002(store, 15.0, now=later) == []


def test_scan_reads_the_monitor_store_when_there_is_one(tmp_path):
    from bidoctor.cli.main import _monitor_store
    from bidoctor.core.paths import Paths
    from bidoctor.monitor.store import Store

    paths = Paths(tmp_path)
    with _monitor_store(paths) as st:
        assert st is None  # no monitor
    paths.data.mkdir(parents=True)
    Store(paths.data / "monitor.db", free_bytes=lambda: 10 << 30).close()
    with _monitor_store(paths) as st:
        assert st is not None and st.readonly
    (paths.data / "monitor.db").write_bytes(b"not a database" * 100)
    with _monitor_store(paths) as st:
        assert st is None  # damaged: the scan works without it
    with _monitor_store(None) as st:
        assert st is None  # offline analysis of given files


def put(st, values, end=NOW, metric="fps", subject="camera:cam1", source="api"):
    """Per-minute samples ending at ``end``, oldest first."""
    series = Series(source, subject, metric, "x")
    n = len(values)
    st.write([Sample(series, end - (n - 1 - i) * 60, 4, v, v, v, v) for i, v in enumerate(values)])


def test_too_few_recent_minutes_are_not_judged(store):
    # The monitor restarted: a day of 15 fps, a gap, then two low minutes.
    put(store, [15.0] * (24 * 60), end=NOW - 40 * 60)
    put(store, [6.0, 6.0], end=NOW)
    assert api002(store, 6.0) == []
    put(store, [6.0] * 5, end=NOW + 5 * 60)  # five low minutes: now it counts
    (f,) = api002(store, 6.0, now=NOW + 5 * 60)
    assert f.title == "Camera sends fewer frames than usual"


def test_a_deliberate_cut_becomes_usual_in_about_three_days(store):
    day = 24 * 60
    put(store, [15.0] * (3 * day) + [6.0] * day)  # cut to 6 fps a day ago
    (f,) = api002(store, 6.0)
    assert "about 3 days later" in " ".join(f.fix)
    put(store, [6.0] * (2 * day), end=NOW + 2 * day * 60)  # three days after the cut
    assert api002(store, 6.0, now=NOW + 2 * day * 60) == []


def test_freshness_is_judged_from_the_camera_not_the_whole_store(store):
    put(store, [15.0] * (24 * 60), end=NOW - 3 * 3600)  # this camera stopped 3 hours ago
    put(store, [1.0] * 10, end=NOW, metric="loss_pct", subject="camera:other", source="ping")
    (f,) = api002(store, 6.0)
    assert "now 6 fps (live)" in " ".join(f.evidence)
