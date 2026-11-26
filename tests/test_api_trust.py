"""PR 1: the API boundary, per-command validation, coverage, and held findings."""

import threading
import time
import urllib.error
import urllib.request
from types import SimpleNamespace

import pytest

from bidoctor.api.client import ApiError, BlueIrisApi, LoginGuard, _NoRedirect
from bidoctor.api.snapshot import ApiSnapshot, BadAnswer, CameraState, parse_camlist
from bidoctor.core.secrets import Credentials
from bidoctor.monitor.collectors.api import ApiCollector
from bidoctor.monitor.store import DAY, Store
from bidoctor.rules.coverage import camera_states, coverage, held_keys, unevaluated
from bidoctor.rules.engine import Context

CREDS = Credentials("viewer", "pw")


class Recorder:
    """A fake transport that records every request body."""

    def __init__(self):
        self.bodies = []

    def __call__(self, req, timeout=None):
        import json

        self.bodies.append(json.loads(req.data))
        raise AssertionError("no request should have been sent")


def test_only_diagnostic_commands_and_no_parameters():
    rec = Recorder()
    api = BlueIrisApi("http://127.0.0.1:81", CREDS, opener=rec)
    for cmd in ("camconfig", "config", "trigger", "ptz", "login", "logout", "sysconfig"):
        with pytest.raises(ValueError, match="does not send"):
            api.call(cmd)
    with pytest.raises(TypeError):
        api.call("status", camera="x")  # no keyword parameters at all
    assert rec.bodies == []


def test_redirects_are_refused():
    req = urllib.request.Request("http://127.0.0.1:81/json")
    with pytest.raises(urllib.error.HTTPError, match="redirect refused"):
        _NoRedirect().redirect_request(req, None, 302, "Found", {}, "http://192.0.2.9/")


@pytest.mark.parametrize(
    ("data", "count"),
    [([], 0), ([{"optionValue": "gate", "isOnline": True}], 1),
     ([{"optionValue": "index", "group": ["a"]}, {"x": 1}, "junk"], 0)],
)  # fmt: skip
def test_camlist_shapes(data, count):
    assert len(parse_camlist(data)) == count  # an empty list is a valid answer


@pytest.mark.parametrize("bad", [None, {}, "cams", 3])
def test_malformed_camlist_is_an_error(bad):
    with pytest.raises(BadAnswer):
        parse_camlist(bad)


def test_values_missing_null_zero_and_non_finite_stay_distinct():
    c = CameraState.from_api({"optionValue": "a", "FPS": "nan", "nNoSignal": None,
                              "isNoSignal": "yes", "isOnline": 1})  # fmt: skip
    assert c.fps is None and c.no_signal_count is None
    assert c.no_signal is None  # "yes" is not a supported flag: unknown, not True or False
    assert c.online is True  # 1 is the older builds' true
    z = CameraState.from_api({"optionValue": "a", "FPS": 0, "nNoSignal": 0, "isNoSignal": False})
    assert z.fps == 0.0 and z.no_signal_count == 0 and z.no_signal is False
    m = CameraState.from_api({"optionValue": "a", "FPS": float("inf")})
    assert m.fps is None and m.no_signal is None and m.online is None


class FakeApi:
    def __init__(self, cams=None, status=None):
        self.answers = {"camlist": cams, "status": status}
        self.session = SimpleNamespace(admin=False, data={"version": "6.1.6.2"})

    def call(self, cmd):
        a = self.answers[cmd]
        if isinstance(a, Exception):
            raise a
        return a


CAM = {"optionValue": "gate", "isEnabled": True, "isOnline": True, "isNoSignal": False,
       "FPS": 15.0, "BPS": 100000, "nNoSignal": 0}  # fmt: skip


def test_partial_success_keeps_what_worked():
    c = ApiCollector(FakeApi(cams=[CAM], status=ApiError("status failed")))
    out = c.collect(1000)
    assert c.snapshot.ok and c.snapshot.cameras_ok and c.snapshot.camera("gate")
    assert c.snapshot.commands["status"] == "status failed"
    assert any(getattr(r, "series", None) and r.series.metric == "fps" for r in out)

    c = ApiCollector(FakeApi(cams=ApiError("camlist failed"), status={"cpu": 20, "profile": 1}))
    c.collect(1000)
    assert c.snapshot.ok and not c.snapshot.cameras_ok and c.snapshot.status["cpu"] == 20

    c = ApiCollector(FakeApi(cams={"not": "a list"}, status={"cpu": 1}))
    c.collect(1000)
    assert not c.snapshot.cameras_ok  # malformed is a failure, not "no cameras"

    c = ApiCollector(FakeApi(cams=ApiError("refused"), status=ApiError("refused")))
    with pytest.raises(ApiError):
        c.collect(1000)
    assert c.snapshot.ok is False and c.snapshot.error == "refused"  # API-004 can report it


def test_concurrent_login_attempts_are_serialised(tmp_path):
    guard = LoginGuard(tmp_path / "api-login.json")
    order = []
    inside = threading.Event()

    def first():
        with guard.attempt():
            order.append("first in")
            inside.set()
            time.sleep(0.5)
            order.append("first out")

    def second():
        inside.wait(5)
        with guard.attempt():
            order.append("second in")

    a, b = threading.Thread(target=first), threading.Thread(target=second)
    a.start()
    b.start()
    a.join(10)
    b.join(10)
    assert order == ["first in", "first out", "second in"]


def bi_with(*names):
    cams = [SimpleNamespace(name=n.title(), short_name=n, enabled=True) for n in names]
    return SimpleNamespace(cameras=cams, version="6.1.6.2")


def cam(short, **kw):
    base = {"short_name": short, "display_name": short.title(), "enabled": True, "online": True,
            "no_signal": False, "paused": False, "fps": 15.0, "no_signal_count": 0, "error": None}  # fmt: skip  # noqa: E501
    return CameraState(**{**base, **kw})


def test_healthy_no_signal_and_unobservable_are_told_apart():
    snap = ApiSnapshot(ok=True, commands={"camlist": "ok"},
                       cameras=[cam("gate"), cam("pool", no_signal=True),
                                cam("deck", no_signal=None, online=None)])  # fmt: skip
    ctx = Context(bi=bi_with("gate", "pool", "deck", "yard"), api=snap)
    states = {c["key"]: (c["state"], c["reason"]) for c in camera_states(ctx)}
    assert states["camera:gate"] == ("healthy", None)
    assert states["camera:pool"] == ("no_signal", None)
    assert states["camera:deck"][0] == "unobservable"
    assert states["camera:yard"] == ("unobservable", "not in Blue Iris's camera list for this user")
    assert "API-001@camera:yard" in held_keys(ctx) and "API-001@camera:gate" not in held_keys(ctx)

    failed = Context(bi=bi_with("gate"), api=ApiSnapshot(ok=True, commands={"camlist": "x"}))
    assert camera_states(failed)[0]["state"] == "unobservable"
    assert "API-001" in unevaluated(failed) and "API-003" not in unevaluated(failed)
    cov = coverage(failed)
    assert cov["api"]["status"] == "partial" and "API-001" in cov["not_evaluated"]
    assert coverage(Context(bi=bi_with("gate")))["api"] == {"status": "not used"}


def finding(key):
    return {"key": key, "rule_id": key.split("@")[0], "subject": "", "title": "t",
            "severity": "high", "muted": False, "muted_until": None}  # fmt: skip


def test_a_gap_in_the_data_never_clears_a_finding(tmp_path):
    t = 1_795_000_000
    with Store(tmp_path / "m.db", free_bytes=lambda: 10 << 30) as st:
        st.update_findings([finding("API-001@camera:gate")], t)
        # Two days without a camera list: held, not resolved.
        for h in range(1, 49):
            st.update_findings([], t + h * 3600, held_rules={"API-001": "no camera list"})
        (f,) = st.findings("open")
        assert f.held == "no camera list"
        # The camera list is back and the camera is fine: resolved only 24 h later.
        back = t + 49 * 3600
        st.update_findings([], back)
        assert st.findings("open")[0].held is None
        st.update_findings([], back + DAY - 3600)
        assert st.findings("open")
        st.update_findings([], back + DAY)
        assert st.findings("resolved")
        # Per camera too: a camera not observed holds its own finding only.
        st.update_findings([finding("API-001@camera:pool"), finding("API-001@camera:deck")], t)
        st.update_findings([], t + 2 * DAY, held_keys={"API-001@camera:pool": "hidden"})
        assert [f.key for f in st.findings("open")] == ["API-001@camera:pool"]


def test_findings_json_has_coverage(tmp_path):
    from bidoctor.core.scan import ScanResult

    snap = ApiSnapshot(ok=True, commands={"camlist": "ok", "status": "ok"}, cameras=[cam("gate")])
    ctx = Context(bi=bi_with("gate"), api=snap)
    from datetime import UTC, datetime

    r = ScanResult(datetime.now(UTC), datetime.now(UTC), [], [], ctx, None)
    data = r.to_dict()
    assert data["coverage"]["cameras"][0]["state"] == "healthy"
    assert data["coverage"]["api"]["status"] == "ok"
