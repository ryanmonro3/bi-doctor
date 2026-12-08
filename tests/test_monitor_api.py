"""The Blue Iris API collector with a fake API (answers shaped like Blue Iris 6)."""

from bidoctor.api.client import ApiError
from bidoctor.monitor.collectors.api import DOWN_AFTER, MAX_GAP, ApiCollector, _uptime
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
        answer = self.cams if cmd == "camlist" else self.status
        if isinstance(answer, Exception):
            raise answer
        return answer

    def logout(self):
        self.logged_out = True


def kinds(records, kind):
    return [r for r in records if isinstance(r, kind)]


class Clocked:
    """The collector with a monotonic clock that follows the test's times (or not)."""

    def __init__(self, api):
        self.mono = 0.0
        self.c = ApiCollector(api, clock=lambda: self.mono)

    def at(self, now, mono=None):
        self.mono = now if mono is None else mono
        return kinds(self.c.collect(now), Event)

    def every(self, start, end, step=15):
        """Polls from start to end inclusive; the events of all of them."""
        out = []
        for t in range(start, end + 1, step):
            out += self.at(t)
        return out


def paused(name):
    return {**cam(name, ok=False), "isPaused": True}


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
    assert samples[("drive:e:", "total_mb")] == 953867  # the drive gauge on the dashboard
    assert ("folder:", "used_mb") not in samples  # unused folder slots are skipped
    assert kinds(c.collect(1015), Sample) == []  # storage only every 5 minutes
    assert kinds(c.collect(1300), Sample)


def test_a_camera_is_down_only_after_a_minute_and_up_again_with_the_time():
    api = FakeApi()
    c = Clocked(api)
    c.at(1000)
    api.cams = [cam("Gate", ok=False)]
    assert c.at(1015) == []  # reconnecting, not down yet
    api.cams = [cam("Gate")]
    assert c.at(1030) == []  # back within a minute: nothing to report
    api.cams = [cam("Gate", ok=False)]
    (down,) = c.every(2000, 2000 + int(DOWN_AFTER))
    assert (down.kind, down.ts, down.data) == ("camera_down", 2000, {"error": "Failed to connect"})
    assert c.every(2075, 2195) == []  # reported once
    api.cams = [cam("Gate")]
    (up,) = c.at(2200)
    assert up.kind == "camera_up" and up.data == {"down_s": 200}


def test_a_camera_down_when_the_monitor_starts_needs_a_minute_too():
    api = FakeApi()
    api.cams = [cam("Gate", ok=False)]
    c = Clocked(api)
    assert c.every(1000, 1045) == []
    (down,) = c.at(1060)
    assert down.kind == "camera_down" and down.ts == 1000


def test_a_gap_in_polling_does_not_count_as_a_minute_down():
    api = FakeApi()
    api.cams = [cam("Gate", ok=False)]
    c = Clocked(api)
    c.at(1000)
    api.cams = ApiError("camlist failed")  # status still answers
    assert c.every(1015, 1090) == []
    api.cams = [cam("Gate", ok=False)]
    assert c.at(1100) == []  # 100 s since the first look, but not watched in between
    assert c.every(1115, 1145) == []
    (down,) = c.at(1160)
    assert down.ts == 1100  # the minute starts again at the first look after the gap


def test_pausing_or_disabling_a_down_camera_is_not_a_recovery():
    api = FakeApi()
    api.cams = [cam("Gate", ok=False)]
    c = Clocked(api)
    c.every(1000, 1060)
    api.cams = [paused("Gate")]
    (ended,) = c.at(1075)
    assert ended.kind == "camera_down_ended" and ended.data == {"down_s": 75, "reason": "paused"}
    api.cams = [cam("Gate")]
    assert c.at(1090) == []  # unpaused and healthy: there was no outage open to close
    api.cams = [cam("Gate", ok=False)]
    c.every(2000, 2060)
    api.cams = [{**cam("Gate", ok=False), "isEnabled": False}]
    (ended,) = c.at(2075)
    assert ended.data["reason"] == "disabled"
    api.cams = [paused("Gate")]
    assert c.every(3000, 3300) == []  # paused cameras never go down


def test_a_recovery_after_a_gap_says_how_long_the_camera_was_not_watched():
    api = FakeApi()
    api.cams = [cam("Gate", ok=False)]
    c = Clocked(api)
    c.every(1000, 1060)
    api.cams = ApiError("camlist failed")
    c.every(1075, 1290)
    api.cams = [cam("Gate")]
    (up,) = c.at(1300)
    assert up.data == {"down_s": 300, "unobserved_s": 240}  # it came back in those 240 s


def test_a_camera_missing_from_the_list_is_not_guessed_at():
    api = FakeApi()
    api.cams = [cam("Gate", ok=False), cam("Pool")]
    c = Clocked(api)
    c.every(1000, 1030)
    api.cams = [cam("Pool")]  # Gate removed or hidden: not known which
    assert c.at(1045) == []
    assert c.c.tracks["camera:gate"].state == "unobservable"
    api.cams = [cam("Gate", ok=False), cam("Pool")]
    assert c.every(1060, 1105) == []  # the minute starts again when it is back
    (down,) = c.at(1120)
    assert down.ts == 1060
    api.cams = [cam("Pool")]
    assert c.every(1135, 1500) == []  # a reported outage stays open while not seen
    assert c.c.tracks["camera:gate"].state == "down"
    api.cams = [cam("Gate"), cam("Pool")]
    (up,) = c.at(1515)
    assert up.kind == "camera_up" and up.data["unobserved_s"] == 395


def test_elapsed_time_comes_from_the_monotonic_clock():
    api = FakeApi()
    api.cams = [cam("Gate", ok=False)]
    c = Clocked(api)
    c.at(5000, mono=0)
    c.at(1000, mono=15)  # the wall clock went back an hour
    assert c.at(1015, mono=30) == [] and c.at(1030, mono=45) == []
    (down,) = c.at(1045, mono=60)
    assert down.ts == 5000
    api.cams = [cam("Gate")]
    (up,) = c.at(1060, mono=75)
    assert up.data == {"down_s": 75}
    assert MAX_GAP < DOWN_AFTER


def test_uptime_is_read_as_a_growing_number():
    assert _uptime("1:02:03:04") == 86400 + 2 * 3600 + 3 * 60 + 4
    assert _uptime("1:00") == 60 and _uptime(120) == 120
    assert _uptime("") is None and _uptime("2 days") is None and _uptime(True) is None
    assert _uptime("1:2:3:4:5") is None and _uptime(-1) is None


def test_a_blue_iris_restart_rebaselines_the_no_signal_counter():
    api = FakeApi()
    api.status = {**STATUS, "uptime": "0:05:00:00"}
    api.cams = [cam("Gate", nns=3)]
    c = Clocked(api)
    c.at(1000)
    api.status = {**STATUS, "uptime": "0:00:02:00"}  # restarted, and the counter is already 5
    api.cams = [cam("Gate", nns=5)]
    assert c.at(1015) == []  # 5 since the restart, not 2 more
    api.cams = [cam("Gate", nns=6)]
    api.status = {**STATUS, "uptime": "0:00:02:15"}
    (e,) = c.at(1030)
    assert e.data["added"] == 1
    # The monitor restarted too: the saved uptime still shows a restart while it was off.
    again = Clocked(api)
    again.c.restore(c.c.state())
    api.status = {**STATUS, "uptime": "0:00:01:00"}
    api.cams = [cam("Gate", nns=9)]
    assert again.at(5000) == []
    assert again.c.no_signal == {"camera:gate": 9}


def test_a_new_blue_iris_version_is_a_restart():
    from types import SimpleNamespace

    api = FakeApi()
    api.session = SimpleNamespace(admin=False, data={"version": "6.1.6.2"})
    api.cams = [cam("Gate", nns=4)]
    c = Clocked(api)
    c.at(1000)
    api.session.data = {"version": "6.1.6.3"}
    api.cams = [cam("Gate", nns=7)]
    assert c.at(1015) == []
    assert c.c.state()["version"] == "6.1.6.3"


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
