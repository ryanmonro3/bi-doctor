"""Blue Iris API client, login guard, credential storage and live-status rules."""

import io
import json
import sys

import pytest

from bidoctor.api.client import (
    ApiError,
    BlueIrisApi,
    LoginGuard,
    LoginPaused,
    LoginRefused,
    login_response,
)
from bidoctor.api.snapshot import ApiSnapshot, CameraState, take_snapshot
from bidoctor.core import secrets
from bidoctor.core.paths import Paths
from bidoctor.rules.engine import Context, run_rules

FAKE_PW = "not-a-real-password"  # noqa: S105 - test value
CREDS = secrets.Credentials("viewer-test", FAKE_PW)


class FakeServer:
    """Answers like Blue Iris: challenge, md5 check, then status/camlist."""

    def __init__(self, password=FAKE_PW, admin=False, cams=None):
        self.password = password
        self.admin = admin
        self.cams = cams or []
        self.calls = []

    def __call__(self, req, timeout=None):
        body = json.loads(req.data)
        self.calls.append(body)
        cmd = body["cmd"]
        if cmd == "login" and "response" not in body:
            out = {"result": "fail", "session": "abc123"}
        elif cmd == "login":
            good = login_response("viewer-test", "abc123", self.password)
            out = (
                {
                    "result": "success",
                    "session": "abc123",
                    "data": {"admin": self.admin, "version": "6.0.9.17"},
                }
                if body["response"] == good
                else {"result": "fail", "data": {"reason": "Invalid credentials"}}
            )
        elif cmd == "status":
            out = {"result": "success", "data": {"cpu": 12, "mem": "1.2G", "uptime": "1:00"}}
        elif cmd == "camlist":
            out = {"result": "success", "data": self.cams}
        else:
            out = {"result": "success"}
        return io.BytesIO(json.dumps(out).encode())


def test_login_sends_md5_challenge_not_password(tmp_path):
    server = FakeServer()
    api = BlueIrisApi("http://127.0.0.1:81", CREDS, opener=server)
    s = api.login()
    assert s.session == "abc123"
    assert not s.admin
    sent = json.dumps(server.calls)
    assert "not-a-real-password" not in sent
    assert server.calls[1]["response"] == login_response("viewer-test", "abc123", CREDS.password)


def test_guard_stops_after_two_failures_then_waits(tmp_path):
    clock = [1000.0]
    guard = LoginGuard(tmp_path / "g.json", now=lambda: clock[0])
    server = FakeServer(password="different")
    api = BlueIrisApi("http://127.0.0.1:81", CREDS, guard=guard, opener=server)
    for _ in range(2):
        with pytest.raises(LoginRefused):
            api.login()
    n = len(server.calls)
    with pytest.raises(LoginPaused):
        api.login()
    assert len(server.calls) == n  # third attempt never reached Blue Iris
    clock[0] += 15 * 60 + 1
    with pytest.raises(LoginRefused):
        api.login()


def test_guard_resets_after_success(tmp_path):
    guard = LoginGuard(tmp_path / "g.json")
    bad = BlueIrisApi(
        "http://127.0.0.1:81", CREDS, guard=guard, opener=FakeServer(password="other")
    )
    with pytest.raises(LoginRefused):
        bad.login()
    BlueIrisApi("http://127.0.0.1:81", CREDS, guard=guard, opener=FakeServer()).login()
    assert json.loads((tmp_path / "g.json").read_text())["failures"] == 0


def test_snapshot_skips_groups_and_reads_cameras():
    cams = [
        {"optionValue": "Index", "optionDisplay": "All cameras", "group": ["a"]},
        {"optionValue": "@grp", "optionDisplay": "Group"},
        {
            "optionValue": "cam1",
            "optionDisplay": "Cam 1",
            "isEnabled": True,
            "isOnline": True,
            "isNoSignal": False,
            "isPaused": False,
            "FPS": 14.5,
            "nNoSignal": 3,
        },
    ]
    snap = take_snapshot(BlueIrisApi("http://127.0.0.1:81", CREDS, opener=FakeServer(cams=cams)))
    assert snap.ok
    assert snap.commands == {"status": "ok", "camlist": "ok"}
    assert [c.short_name for c in snap.cameras] == ["cam1"]
    assert snap.cameras[0].fps == 14.5
    assert snap.server_version == "6.0.9.17"
    assert snap.status["cpu"] == 12


def test_snapshot_reports_login_failure():
    snap = take_snapshot(
        BlueIrisApi("http://127.0.0.1:81", CREDS, opener=FakeServer(password="other"))
    )
    assert not snap.ok
    assert "refused" in snap.error


def test_credentials_repr_hides_password():
    assert "not-a-real-password" not in repr(CREDS)
    assert "not-a-real-password" not in str(CREDS)


@pytest.mark.skipif(sys.platform != "win32", reason="DPAPI is Windows only")
def test_dpapi_round_trip(tmp_path):
    paths = Paths(tmp_path)
    path = secrets.save(CREDS, paths)
    assert b"not-a-real-password" not in path.read_bytes()
    assert secrets.load(paths) == CREDS
    assert secrets.delete(paths)
    assert secrets.load(paths) is None


def cam_state(name, **kw):
    base = dict(
        short_name=name,
        display_name=name,
        enabled=True,
        online=True,
        no_signal=False,
        paused=False,
        fps=15.0,
        no_signal_count=0,
        error=None,
    )
    base.update(kw)
    return CameraState(**base)


def ids(ctx):
    return sorted(
        {f.rule_id for f in run_rules(ctx, only=["API-001", "API-002", "API-003", "API-004"])[0]}
    )


def test_api_rules():
    assert ids(Context()) == []
    assert ids(Context(api=ApiSnapshot(ok=False, error="x"))) == []  # not a login problem
    assert ids(Context(api=ApiSnapshot(ok=False, error="x", login_failed=True))) == ["API-004"]
    snap = ApiSnapshot(
        ok=True, admin=True, commands={"camlist": "ok"}, cameras=[cam_state("a", no_signal=True)]
    )
    assert ids(Context(api=snap)) == ["API-001", "API-003"]
    paused = ApiSnapshot(
        ok=True, admin=False, cameras=[cam_state("a", no_signal=True, paused=True)]
    )
    assert ids(Context(api=paused)) == []


def test_api002_low_fps_against_registry_setting():
    from bidoctor.discovery import model

    cam = {"values": {"shortname": "cam1", "enabled": 1, "interval": 666667}, "keys": {}}
    bi = model.from_tree({"values": {}, "keys": {"Cameras": {"values": {}, "keys": {"cam1": cam}}}})
    assert bi.cameras[0].expected_fps == 15.0
    fine = ApiSnapshot(ok=True, commands={"camlist": "ok"}, cameras=[cam_state("cam1", fps=14.0)])
    assert ids(Context(bi=bi, api=fine)) == []

    def api002(ctx):
        return [(f.severity.label, f.title) for f in run_rules(ctx, only=["API-002"])[0]]

    # Steady low rate on a healthy link, and no history: Blue Iris's max frame rate may
    # be higher than the camera is set to, so nothing is reported.
    steady = ApiSnapshot(ok=True, commands={"camlist": "ok"}, cameras=[cam_state("cam1", fps=7.0)])
    assert api002(Context(bi=bi, api=steady)) == []

    # No-signal events since Blue Iris started are dropouts (NET-001), not lost
    # frames, so they alone do not make it medium.
    dropouts = ApiSnapshot(
        ok=True, commands={"camlist": "ok"}, cameras=[cam_state("cam1", fps=7.0, no_signal_count=4)]
    )
    assert api002(Context(bi=bi, api=dropouts)) == []

    # The ping test showing loss does.
    from bidoctor.core.probe import ProbeResult

    bad_ping = ProbeResult("cam1", "192.0.2.10", 554, 60, 50, [20.0] * 50)
    ctx = Context(bi=bi, api=steady, probes=[bad_ping])
    assert api002(ctx) == [("medium", "Camera is losing frames")]


def test_api002_log_history_alone_does_not_mean_losing_frames():
    # Seen live: a Wi-Fi camera with many stream losses over the last month now
    # delivers a steady 15 of 30 fps, with a clean ping test and no no-signal events.
    # That is a settings mismatch today; NET-001 already reports the history.
    from datetime import datetime, timedelta

    from bidoctor.analysis.logsummary import summarize
    from bidoctor.core.probe import ProbeResult
    from bidoctor.discovery import model
    from bidoctor.discovery.bilog import LogEntry

    cam = {"values": {"shortname": "cam1", "enabled": 1, "interval": 333334}, "keys": {}}
    bi = model.from_tree({"values": {}, "keys": {"Cameras": {"values": {}, "keys": {"cam1": cam}}}})
    t0 = datetime(2026, 11, 1)
    entries = [LogEntry(0, t0, "App", "start"), LogEntry(0, t0 + timedelta(days=20), "App", "end")]
    entries += [
        LogEntry(0, t0 + timedelta(hours=h), "cam1", "Signal: main stream loss")
        for h in range(0, 20 * 24, 2)
    ]  # 12 losses a day
    logs = summarize(entries)
    clean_ping = ProbeResult("cam1", "192.0.2.10", 554, 60, 58, [20.0] * 58)  # 3% loss
    steady = ApiSnapshot(ok=True, commands={"camlist": "ok"}, cameras=[cam_state("cam1", fps=15.1)])

    # Without history it is not reported at all (seen live on two cameras).
    ctx = Context(bi=bi, logs=logs, probes=[clean_ping], api=steady)
    assert run_rules(ctx, only=["API-002"])[0] == []

    # Seen live: a camera that drops for ~30 s every hour (26 no-signal events since
    # Blue Iris started) but sends a steady 15 fps with a clean ping is not losing
    # frames. The count is shown as context only.
    flaky = ApiSnapshot(
        ok=True,
        commands={"camlist": "ok"},
        cameras=[cam_state("cam1", fps=15.1, no_signal_count=26)],
    )
    ctx = Context(bi=bi, logs=logs, probes=[clean_ping], api=flaky)
    assert run_rules(ctx, only=["API-002"])[0] == []


@pytest.mark.skipif(sys.platform != "win32", reason="DPAPI is Windows only")
def test_set_credentials_cli(tmp_path, monkeypatch, capsys):
    import getpass

    from bidoctor.cli.main import main

    monkeypatch.setenv("BIDOCTOR_HOME", str(tmp_path))
    monkeypatch.setattr(getpass, "getpass", lambda prompt="": FAKE_PW)
    assert main(["set-credentials", "--user", "viewer-test"]) == 0
    out = capsys.readouterr().out
    assert FAKE_PW not in out
    assert secrets.load(Paths(tmp_path)) == CREDS
    assert main(["set-credentials", "--remove"]) == 0
    assert secrets.load(Paths(tmp_path)) is None


# --- long-running behaviour (the 0.2 monitor keeps one client for days) ---------------


class ExpiringServer(FakeServer):
    """Accepts one command per session, then says the session is invalid."""

    def __init__(self, **kw):
        super().__init__(**kw)
        self.logins = 0
        self.used = set()

    def __call__(self, req, timeout=None):
        body = json.loads(req.data)
        if body["cmd"] == "login" and "response" in body:
            self.logins += 1
            sid = f"s{self.logins}"
            out = {"result": "success", "session": sid, "data": {"admin": False}}
            return io.BytesIO(json.dumps(out).encode())
        if body["cmd"] == "login":
            return io.BytesIO(json.dumps({"result": "fail", "session": "abc123"}).encode())
        sid = body.get("session")
        if sid in self.used:
            out = {"result": "fail", "data": {"reason": "Invalid session"}}
        else:
            self.used.add(sid)
            out = {"result": "success", "data": []}
        return io.BytesIO(json.dumps(out).encode())


def test_expired_session_logs_in_again_once():
    server = ExpiringServer()
    api = BlueIrisApi("http://127.0.0.1:81", CREDS, opener=server)
    for _ in range(5):
        assert api.call("camlist") == []
    assert server.logins == 5  # one fresh login per expired session, never a loop


def test_other_command_failures_do_not_relogin():
    class Refusing(FakeServer):
        def __call__(self, req, timeout=None):
            body = json.loads(req.data)
            if body["cmd"] == "status":
                return io.BytesIO(json.dumps({"result": "fail", "data": "nope"}).encode())
            return super().__call__(req, timeout)

    server = Refusing()
    api = BlueIrisApi("http://127.0.0.1:81", CREDS, opener=server)
    with pytest.raises(ApiError, match="status"):
        api.call("status")
    assert sum(1 for c in server.calls if c.get("response")) == 1


@pytest.mark.parametrize(
    "failure",
    ["timeout", "refused", "http503", "not json", "json list", "data not a dict"],
)
def test_transport_failures_become_api_errors(failure):
    import urllib.error

    def opener(req, timeout=None):
        if failure == "timeout":
            raise TimeoutError("timed out")
        if failure == "refused":
            raise urllib.error.URLError(ConnectionRefusedError("refused"))
        if failure == "http503":
            raise urllib.error.HTTPError(req.full_url, 503, "busy", {}, None)
        if failure == "not json":
            return io.BytesIO(b"<html>Blue Iris</html>")
        if failure == "json list":
            return io.BytesIO(b"[1, 2]")
        return io.BytesIO(json.dumps({"result": "fail", "session": "s", "data": [1]}).encode())

    api = BlueIrisApi("http://127.0.0.1:81", CREDS, opener=opener)
    with pytest.raises(ApiError):
        api.login()
    snap = take_snapshot(BlueIrisApi("http://127.0.0.1:81", CREDS, opener=opener))
    assert not snap.ok and snap.error


@pytest.mark.parametrize("content", ["{not json", "[1, 2]", '{"failures": "x"}', ""])
def test_damaged_guard_file_is_ignored(tmp_path, content):
    path = tmp_path / "g.json"
    path.write_text(content, "utf-8")
    guard = LoginGuard(path)
    guard.check()  # must not raise or block
    BlueIrisApi("http://127.0.0.1:81", CREDS, guard=guard, opener=FakeServer()).login()


class ReconnectingServer(FakeServer):
    """camlist answers come from a list, one per call: a camera that drops and returns."""

    def __init__(self, answers):
        super().__init__()
        self.answers = answers

    def __call__(self, req, timeout=None):
        if json.loads(req.data)["cmd"] == "camlist":
            self.cams = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        return super().__call__(req, timeout)


def _cam(name, ok):
    return {
        "optionValue": name,
        "optionDisplay": name.title(),
        "isEnabled": True,
        "isOnline": ok,
        "isNoSignal": not ok,
        "FPS": 15.0 if ok else 0.0,
        "error": "" if ok else "Failed to connect",
    }


def test_reconnecting_camera_is_rechecked_not_reported():
    # Seen live: a camera that drops for ~30 s every hour was caught mid-reconnect
    # and reported as "no signal right now" (high) although it was back seconds later.
    from bidoctor.rules.engine import run_rules

    answers = [
        [_cam("cam2", False), _cam("cam3", True)],
        [_cam("cam2", False), _cam("cam3", True)],
        [_cam("cam2", True), _cam("cam3", True)],
    ]
    waits = []
    api = BlueIrisApi("http://127.0.0.1:81", CREDS, opener=ReconnectingServer(answers))
    snap = take_snapshot(api, recheck_seconds=60, recheck_step=15, sleep=waits.append)
    assert waits == [15, 15]
    assert snap.recovered == {"Cam2": 30}
    assert snap.camera("cam2").fps == 15.0
    assert run_rules(Context(api=snap), only=["API-001"])[0] == []


def test_camera_still_down_after_recheck_is_reported():
    from bidoctor.rules.engine import run_rules

    waits = []
    api = BlueIrisApi(
        "http://127.0.0.1:81", CREDS, opener=ReconnectingServer([[_cam("cam2", False)]])
    )
    snap = take_snapshot(api, recheck_seconds=60, recheck_step=15, sleep=waits.append)
    assert waits == [15, 15, 15, 15]
    assert snap.recovered == {}
    (f,) = run_rules(Context(api=snap), only=["API-001"])[0]
    assert f.severity.label == "high"


def test_no_recheck_when_all_cameras_are_fine():
    waits = []
    api = BlueIrisApi(
        "http://127.0.0.1:81", CREDS, opener=ReconnectingServer([[_cam("cam3", True)]])
    )
    take_snapshot(api, recheck_seconds=60, sleep=waits.append)
    assert waits == []


def test_snapshot_always_logs_out():
    server = FakeServer(cams=[{"optionValue": "a", "isEnabled": True}])
    take_snapshot(BlueIrisApi("http://127.0.0.1:81", CREDS, opener=server))
    assert server.calls[-1]["cmd"] == "logout"


def test_api002_points_to_net001_only_when_net001_reports_it():
    # Seen live: Sidedoor lost its stream 3 times a day, below NET-001's threshold,
    # yet the evidence said "see NET-001" for a finding that did not exist.
    from datetime import datetime, timedelta

    from bidoctor.analysis.logsummary import summarize
    from bidoctor.core.probe import ProbeResult
    from bidoctor.discovery import model
    from bidoctor.discovery.bilog import LogEntry
    from bidoctor.rules.helpers import FREQUENT_LOSSES_PER_DAY

    cam = {"values": {"shortname": "cam1", "enabled": 1, "interval": 333334}, "keys": {}}
    bi = model.from_tree({"values": {}, "keys": {"Cameras": {"values": {}, "keys": {"cam1": cam}}}})
    steady = ApiSnapshot(ok=True, commands={"camlist": "ok"}, cameras=[cam_state("cam1", fps=15.0)])
    t0 = datetime(2026, 11, 1)

    def run_with(per_day):
        entries = [LogEntry(0, t0, "App", "a"), LogEntry(0, t0 + timedelta(days=20), "App", "b")]
        step = 24 // per_day
        entries += [
            LogEntry(0, t0 + timedelta(hours=h), "cam1", "Signal: main stream loss")
            for h in range(0, 20 * 24, step)
        ]
        bad_ping = ProbeResult("cam1", "192.0.2.10", 554, 60, 50, [20.0] * 50)
        ctx = Context(bi=bi, logs=summarize(entries), api=steady, probes=[bad_ping])
        api002 = run_rules(ctx, only=["API-002"])[0]
        net001 = run_rules(ctx, only=["NET-001"])[0]
        return " ".join(api002[0].evidence), bool(net001)

    text, reported = run_with(3)
    assert "3 times a day" in text and "NET-001" not in text and not reported
    text, reported = run_with(FREQUENT_LOSSES_PER_DAY + 1)
    assert "(see NET-001)" in text and reported


def test_only_this_pc_and_never_through_a_proxy(monkeypatch):
    import urllib.request

    with pytest.raises(ValueError, match="only talks to Blue Iris on this PC"):
        BlueIrisApi("http://192.0.2.10:81", CREDS)
    BlueIrisApi("http://[::1]:81", CREDS)
    monkeypatch.setenv("HTTP_PROXY", "http://192.0.2.99:3128")
    built = {}
    real = urllib.request.build_opener

    def spy(*handlers):
        built["handlers"] = handlers
        return real(*handlers)

    monkeypatch.setattr(urllib.request, "build_opener", spy)
    BlueIrisApi("http://127.0.0.1:81", CREDS)
    proxy, redirect = built["handlers"]
    assert isinstance(proxy, urllib.request.ProxyHandler) and proxy.proxies == {}
    assert isinstance(redirect, urllib.request.HTTPRedirectHandler)  # refuses redirects


def test_waits_grow_with_each_failure_and_end_at_a_day(tmp_path):
    clock = [1000.0]
    guard = LoginGuard(tmp_path / "g.json", now=lambda: clock[0])
    waits = []
    for _ in range(7):
        guard.failed()
        at = guard.next_try()
        waits.append(round(at - clock[0]) if at else 0)
    assert waits == [0, 15 * 60, 3600, 4 * 3600, 86400, 86400, 86400]
    with pytest.raises(LoginPaused, match="waits until"):
        guard.check()
    guard.succeeded()  # a working login starts again from nothing
    assert guard.next_try() is None
    for _ in range(3):
        guard.failed()
    assert round(guard.next_try() - clock[0]) == 3600
    guard.reset()  # bidoctor set-credentials
    guard.check()


def test_why_the_live_checks_did_not_run_is_their_not_checked_reason():
    from bidoctor.api.client import LoginPaused
    from bidoctor.api.snapshot import is_login_failure
    from bidoctor.rules.coverage import unevaluated

    down = Context(api=ApiSnapshot(ok=False, error="Could not reach the Blue Iris web server"))
    why = unevaluated(down)
    assert why["API-001"] == why["API-002"]
    assert "could not use the Blue Iris web API: Could not reach" in why["API-001"]
    assert is_login_failure(LoginPaused("waits until 2026-12-12 3:00 PM"))
    assert not is_login_failure(OSError("refused"))
