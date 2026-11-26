"""The Blue Iris API collector with a fake API (answers shaped like Blue Iris 6)."""

from bidoctor.monitor.collectors.api import DOWN_AFTER, ApiCollector
from bidoctor.monitor.store import Event
from bidoctor.monitor.summary import Sample


def cam(name, ok=True, fps=15.0, nns=0):
    return {
        "optionValue": name, "optionDisplay": name.title(), "isEnabled": True,
        "isOnline": ok, "isNoSignal": not ok, "isPaused": False,
        "FPS": fps if ok else 0.0, "BPS": 95228, "BPS2": 8723, "nNoSignal": nns,
        "error": "" if ok else "Failed to connect",
    }  # fmt: skip


GROUP = {"optionValue": "index", "optionDisplay": "+All cameras", "group": ["a"], "FPS": 10.0}
STATUS = {
    "cpu": 38, "ram": "4682330112", "profile": 1,
    "disks": [{"disk": "E:", "allocated": 943104, "used": 920222, "free": 33484, "total": 953867}],
    "folders": [{"name": "New", "used": 920168, "age": 130}, {"name": "", "used": 0}],
}  # fmt: skip


class FakeApi:
    def __init__(self):
        self.cams = [GROUP, cam("Gate")]
        self.status = dict(STATUS)
        self.logged_out = False

    def call(self, cmd):
        return self.cams if cmd == "camlist" else self.status

    def logout(self):
        self.logged_out = True


def kinds(records, kind):
    return [r for r in records if isinstance(r, kind)]


def test_readings_and_storage_samples():
    c = ApiCollector(FakeApi())
    out = c.collect(1000)
    readings = {
        (r.series.subject_key, r.series.metric): r.value
        for r in out
        if hasattr(r, "value") and not isinstance(r, Sample)
    }
    assert readings[("camera:gate", "fps")] == 15.0
    assert readings[("camera:gate", "bps")] == 95228 and readings[("camera:gate", "bps2")] == 8723
    assert readings[("process:blueiris", "cpu_pct")] == 38
    assert round(readings[("process:blueiris", "mem_mb")]) == 4465
    assert not any(k[0] == "camera:index" for k in readings)  # groups are skipped
    samples = {(s.series.subject_key, s.series.metric): s.value for s in kinds(out, Sample)}
    assert samples[("drive:e:", "over_mb")] == 33484 - (943104 - 920222)  # Blue Iris's +10.3 GB
    assert samples[("folder:new", "age_h")] == 130
    assert ("folder:", "used_mb") not in samples  # unused folder slots are skipped
    assert kinds(c.collect(1015), Sample) == []  # storage only every 5 minutes
    assert kinds(c.collect(1300), Sample)


def test_a_camera_is_down_only_after_a_minute_and_up_again_with_the_time():
    api = FakeApi()
    c = ApiCollector(api)
    c.collect(1000)
    api.cams = [cam("Gate", ok=False)]
    assert kinds(c.collect(1015), Event) == []  # reconnecting, not down yet
    api.cams = [cam("Gate")]
    assert kinds(c.collect(1030), Event) == []  # back within a minute: nothing to report
    api.cams = [cam("Gate", ok=False)]
    c.collect(2000)
    (down,) = kinds(c.collect(2000 + DOWN_AFTER), Event)
    assert (down.kind, down.ts, down.data) == ("camera_down", 2000, {"error": "Failed to connect"})
    assert kinds(c.collect(2100), Event) == []  # reported once
    api.cams = [cam("Gate")]
    (up,) = kinds(c.collect(2200), Event)
    assert up.kind == "camera_up" and up.data == {"down_s": 200}


def test_no_signal_count_and_profile_changes():
    api = FakeApi()
    c = ApiCollector(api)
    c.collect(1000)
    api.cams = [cam("Gate", nns=3)]
    api.status = {**STATUS, "profile": 2}
    events = {e.kind: e.data for e in kinds(c.collect(1015), Event)}
    assert events["no_signal_count"] == {"count": 3, "added": 3, "from": 1000, "to": 1015}
    assert events["profile_changed"] == {"old": 1, "new": 2}
    api.cams = [cam("Gate", nns=0)]  # Blue Iris restarted: the counter starts again
    assert kinds(c.collect(1030), Event) == []
    saved = c.state()
    again = ApiCollector(api)
    again.restore(saved)
    assert again.profile == 2 and again.no_signal == {"camera:gate": 0}
    c.stop()
    assert api.logged_out
