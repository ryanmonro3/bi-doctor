"""The app's local server: launch keys, sessions and the checks on every request."""

import http.client
import json
import threading
import time

import pytest

from bidoctor.app import page
from bidoctor.app.routes import ROUTES
from bidoctor.app.server import (
    ADMIN_HEADER,
    KEY_SECONDS,
    SESSION_HEADER,
    App,
    ask_running_server,
    read_state,
)
from bidoctor.core.paths import Paths


@pytest.fixture
def app(tmp_path):
    calls = []

    def echo(app, args):
        calls.append(args)
        return 200, {"ok": True, "args": args}

    routes = dict(ROUTES)
    routes[("POST", "/api/echo")] = echo
    a = App(Paths(tmp_path), routes, shell=page.shell)
    t = threading.Thread(target=a.httpd.serve_forever, kwargs={"poll_interval": 0.05})
    t.daemon = True
    t.start()
    a.calls = calls
    yield a
    a.httpd.shutdown()
    a.httpd.server_close()


def request(app, method, path, headers=None, body=None, host=None):
    conn = http.client.HTTPConnection("127.0.0.1", app.port, timeout=5)
    h = {"Host": host or f"127.0.0.1:{app.port}"}
    h.update(headers or {})
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        h.setdefault("Content-Type", "application/json")
    conn.request(method, path, body=data, headers=h)
    r = conn.getresponse()
    raw = r.read()
    conn.close()
    return r.status, dict(r.getheaders()), raw.decode("utf-8")


def session(app):
    """Exchange a launch key for a session token, as the browser does."""
    status, _, html = request(app, "GET", "/?key=" + app.new_key())
    assert status == 200
    boot = json.loads(html.split("id='bd-boot'>", 1)[1].split("</script>", 1)[0])
    assert boot["token"]
    return boot["token"]


def test_a_launch_key_works_once_and_gives_a_session(app):
    key = app.new_key()
    _, _, first = request(app, "GET", "/?key=" + key)
    _, _, second = request(app, "GET", "/?key=" + key)
    assert '"token":"' in first and '"token":null' in second
    assert '"expired":true' in second  # the page says the link was used
    assert '"token":null' in request(app, "GET", "/?key=made-up")[2]


def test_an_old_launch_key_is_refused(app):
    now = [1000.0]
    app.clock = lambda: now[0]
    key = app.new_key()
    now[0] += KEY_SECONDS + 1
    assert app.take_key(key) is None


def test_no_data_without_a_session(app):
    assert request(app, "GET", "/api/status")[0] == 403
    assert request(app, "GET", "/api/status", {SESSION_HEADER: "guess"})[0] == 403
    token = session(app)
    status, _, body = request(app, "GET", "/api/status", {SESSION_HEADER: token})
    assert status == 200 and json.loads(body)["monitor"]["state"] == "never"


def test_the_session_is_never_a_cookie(app):
    _, headers, _ = request(app, "GET", "/?key=" + app.new_key())
    assert not any(k.lower() == "set-cookie" for k in headers)
    token = session(app)
    cookie_only = request(app, "GET", "/api/status", {"Cookie": f"{SESSION_HEADER}={token}"})
    assert cookie_only[0] == 403


def test_wrong_host_is_refused_before_anything_else(app):
    key = app.new_key()
    status, _, _ = request(app, "GET", "/?key=" + key, host="evil.example:80")
    assert status == 403
    assert app.take_key(key) is not None  # the key was not used up by the refused request
    token = session(app)
    for host in (f"localhost:{app.port}", "127.0.0.1", "127.0.0.1:1"):
        assert request(app, "GET", "/api/status", {SESSION_HEADER: token}, host=host)[0] == 403


def test_origin_must_be_this_server(app):
    token = session(app)
    h = {SESSION_HEADER: token, "Origin": "http://evil.example"}
    assert request(app, "GET", "/api/status", h)[0] == 403
    other_port = {SESSION_HEADER: token, "Origin": "http://127.0.0.1:1"}
    assert request(app, "POST", "/api/echo", other_port, body={})[0] == 403
    own = {SESSION_HEADER: token, "Origin": app.origin}
    assert request(app, "POST", "/api/echo", own, body={"a": 1})[0] == 200
    assert app.calls == [{"a": 1}]


def test_posts_need_an_origin_a_json_object_and_a_session(app):
    token = session(app)
    base = {SESSION_HEADER: token}
    assert request(app, "POST", "/api/echo", base, body={})[0] == 403  # no Origin
    with_origin = dict(base, Origin=app.origin)
    assert request(app, "POST", "/api/echo", {"Origin": app.origin}, body={})[0] == 403
    assert request(app, "POST", "/api/echo", with_origin, body=[1, 2])[0] == 400
    form = dict(with_origin, **{"Content-Type": "application/x-www-form-urlencoded"})
    assert request(app, "POST", "/api/echo", form, body={})[0] == 400
    assert app.calls == []


def test_no_cors_and_safe_headers_on_every_answer(app):
    token = session(app)
    for path, h in (("/", {}), ("/api/status", {SESSION_HEADER: token}), ("/nope", {})):
        _, headers, _ = request(app, "GET", path, h)
        assert not any(k.lower().startswith("access-control-") for k in headers)
        assert "frame-ancestors 'none'" in headers["Content-Security-Policy"]
        assert headers["X-Content-Type-Options"] == "nosniff"
        assert headers["Cache-Control"] == "no-store"
        assert headers["Server"] == "bi-doctor"


def test_other_methods_and_paths(app):
    assert request(app, "PUT", "/api/status")[0] == 405
    assert request(app, "GET", "/../../config/config.json")[0] == 404


def test_a_second_start_gets_a_key_with_the_admin_secret(app):
    app.write_state()
    state = read_state(app.paths)
    assert state["port"] == app.port
    key = ask_running_server(state)
    assert key and app.take_key(key)
    assert ask_running_server(dict(state, secret="wrong")) is None
    # A web page cannot ask: it would send an Origin (and does not know the secret).
    h = {ADMIN_HEADER: app.admin_secret, "Origin": app.origin}
    assert request(app, "POST", "/internal/key", h, body={})[0] == 403
    app.remove_state()
    assert read_state(app.paths) is None


def test_remove_state_leaves_a_newer_servers_file(app, tmp_path):
    app.write_state()
    other = App(Paths(tmp_path), {})
    other.write_state()  # a newer server took over
    app.remove_state()
    assert read_state(app.paths)["secret"] == other.admin_secret
    other.close()


def test_a_stopped_server_is_not_asked(tmp_path):
    a = App(Paths(tmp_path), {})
    state = {"port": a.port, "secret": a.admin_secret}
    a.close()
    assert ask_running_server(state, timeout=1) is None


def test_it_stops_when_not_used(tmp_path):
    a = App(Paths(tmp_path), {}, idle_seconds=0.3)
    t0 = time.monotonic()
    a.serve_until_idle(check_every=0.05)
    assert time.monotonic() - t0 < 5


def test_the_page_holds_no_data_and_cannot_be_broken_out_of():
    html = page.shell(None, False)
    assert '"token":null' in html and "</script><script>" not in page.script()
    evil = page.shell("</script><script>alert(1)</script>", False)
    assert "<script>alert(1)" not in evil


def test_the_browser_is_opened_through_a_redirect_file_that_is_removed_once_used(
    tmp_path, monkeypatch
):
    from bidoctor.core import open_report

    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "user"))
    f = open_report.view_redirect("http://127.0.0.1:5/?key=abc'><script>")
    html = f.read_text("utf-8")
    assert "url=http://127.0.0.1:5/?key=abc&#x27;&gt;&lt;script&gt;" in html
    assert "<script>" not in html and f.name == open_report.REDIRECT_NAME
    assert not list(f.parent.glob("*.tmp"))
    used = []
    a = App(Paths(tmp_path), {}, on_session=lambda: used.append(open_report.remove_view_redirect()))
    assert a.take_key("not-a-key") is None and used == [] and f.exists()
    assert a.take_key(a.new_key()) and used == [None] and not f.exists()
    a.close()


def test_the_redirect_file_is_not_written_through_a_link(tmp_path, monkeypatch):
    import os

    from bidoctor.core import open_report

    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "user"))
    view = tmp_path / "user" / "bi-doctor" / "view"
    view.mkdir(parents=True)
    elsewhere = tmp_path / "elsewhere.html"
    elsewhere.write_text("keep", "utf-8")
    try:
        os.symlink(elsewhere, view / open_report.REDIRECT_NAME)
    except OSError:
        pytest.skip("creating a symbolic link needs a privilege on this PC")
    with pytest.raises(OSError):
        open_report.view_redirect("http://127.0.0.1:5/?key=x")
    assert elsewhere.read_text("utf-8") == "keep"


def test_the_dashboard_document_comes_from_the_store(app):
    from bidoctor.app import routes
    from bidoctor.monitor.store import Store, default_path
    from bidoctor.monitor.summary import Sample, Series

    token = session(app)
    h = {SESSION_HEADER: token}
    routes._dashboard_cache.clear()
    status, _, body = request(app, "GET", "/api/dashboard", h)
    assert status == 404 and "has not recorded anything" in json.loads(body)["error"]
    now = int(time.time()) // 60 * 60
    with Store(default_path(app.paths)) as st:
        s = Series("ping", "camera:gate", "loss_pct", "%")
        st.write(samples=[Sample(s, now - 120, 60, 1.5, 0, 3, None)])
    status, _, body = request(app, "GET", "/api/dashboard?days=14", h)
    doc = json.loads(body)
    assert status == 200 and doc["schema"] == "bi-doctor/dashboard"
    assert set(doc["ranges"]) == {"24h", "7d", "14d"} and doc["links"] == []
    assert request(app, "GET", "/api/dashboard?days=2", h)[0] == 400
    assert request(app, "GET", "/api/dashboard?days=lots", h)[0] == 400
    assert request(app, "GET", "/api/dashboard")[0] == 403  # no session, no data
    routes._dashboard_cache.clear()


def test_the_page_draws_the_dashboard_with_its_own_code():
    html = page.shell("t", False)
    assert "BiDoctorDashboard" in html and "id='bd-main'" in html and "id='bd-controls'" in html
    assert "id='bd-data'" not in html  # no data in the page: it is asked for


def test_a_server_from_another_build_is_asked_to_stop(app):
    from bidoctor.app.server import same_build

    app.write_state()
    state = read_state(app.paths)
    assert same_build(state)
    assert not same_build(dict(state, build="0.2.0 (build 1234567)"))
    assert ask_running_server(dict(state, secret="wrong"), path="/internal/stop") is None
    assert not app.idle()
    assert ask_running_server(state, path="/internal/stop") == "stopping"
    assert app.idle()  # serve_until_idle ends at its next check


def reports_tree(paths):
    """Two scans, a daily report and a crash page, as bi-doctor writes them."""
    r = paths.reports
    for name in ("scan-20261209-101500", "scan-20261210-132702"):
        (r / name).mkdir(parents=True)
        (r / name / "findings.html").write_text(f"<h1>{name}</h1>", "utf-8")
    (r / "daily" / "2026-12-09").mkdir(parents=True)
    (r / "daily" / "2026-12-09" / "daily.html").write_text(
        "<a href='../../crashes/20261209-174120/crash.html'>crash</a>", "utf-8"
    )
    (r / "crashes" / "20261209-174120").mkdir(parents=True)
    (r / "crashes" / "20261209-174120" / "crash.html").write_text("<h1>crash</h1>", "utf-8")
    (r / "dashboard" / "20261209-120000").mkdir(parents=True)  # not listed: a page file
    (r / "scan-20261210-132702" / "findings.json").write_text(
        json.dumps(
            {
                "schema": "bi-doctor/findings",
                "finished": "2026-12-10T13:28:00-05:00",
                "findings": [
                    {
                        "key": "NET-001@camera:gate",
                        "rule_id": "NET-001",
                        "severity": "high",
                        "title": "Camera loses its stream often",
                        "subject": "Gate",
                        "summary": "Gate lost its stream 40 times.",
                        "evidence": ["40 losses"],
                        "fix": ["Check the cable"],
                        "docs": "https://github.com/x/y",
                    }
                ],
            }
        ),
        "utf-8",
    )


def test_reports_are_listed_newest_first_and_only_bi_doctors_own(app):
    reports_tree(app.paths)
    h = {SESSION_HEADER: session(app)}
    status, _, body = request(app, "GET", "/api/reports", h)
    kinds = [(r["kind"], r["path"]) for r in json.loads(body)["reports"]]
    assert status == 200 and kinds == [
        ("scan", "scan-20261210-132702/findings.html"),
        ("crash", "crashes/20261209-174120/crash.html"),
        ("scan", "scan-20261209-101500/findings.html"),
        ("daily", "daily/2026-12-09/daily.html"),  # dated to the start of its day
    ]


def test_a_report_is_read_only_by_its_exact_name(app):
    from urllib.parse import quote

    reports_tree(app.paths)
    (app.paths.root / "config").mkdir(exist_ok=True)
    (app.paths.root / "config" / "config.json").write_text("{}", "utf-8")
    h = {SESSION_HEADER: session(app)}
    ok = request(app, "GET", "/api/report?path=" + quote("daily/2026-12-09/daily.html"), h)
    assert ok[0] == 200 and "crash.html" in json.loads(ok[2])["html"]
    for bad in (
        "../config/config.json",
        "scan-20261210-132702/findings.json",
        "scan-20261210-132702/../../config/config.json",
        "/etc/passwd",
        "daily/2026-12-09/../../scan-20261210-132702/findings.html",
        "C:\\Windows\\win.ini",
        "dashboard/20261209-120000/dashboard.html",
    ):
        assert request(app, "GET", "/api/report?path=" + quote(bad), h)[0] == 404, bad
    assert request(app, "GET", "/api/report?path=" + quote("daily/2026-12-09/daily.html"))[0] == 403


def test_findings_get_their_text_from_the_newest_scan(app):
    from bidoctor.monitor.store import Store, default_path

    reports_tree(app.paths)
    h = {SESSION_HEADER: session(app)}
    # Without a monitor: the scan's findings.
    data = json.loads(request(app, "GET", "/api/findings", h)[2])
    assert data["source"] == "scan" and data["scan"]["folder"] == "scan-20261210-132702"
    assert [f["key"] for f in data["findings"]] == ["NET-001@camera:gate"]
    # With the monitor: its findings over time, with the text where the scan has it.
    now = int(time.time())
    found = [
        {
            "key": "NET-001@camera:gate",
            "rule_id": "NET-001",
            "subject": "Gate",
            "title": "Camera loses its stream often",
            "severity": "high",
        },
        {
            "key": "SYS-001",
            "rule_id": "SYS-001",
            "subject": "",
            "title": "Location",
            "severity": "low",
        },
    ]
    with Store(default_path(app.paths)) as st:
        st.update_findings(found, now - 3600)
    data = json.loads(request(app, "GET", "/api/findings", h)[2])
    by_key = {f["key"]: f for f in data["findings"]}
    assert data["source"] == "monitor" and set(by_key) == {"NET-001@camera:gate", "SYS-001"}
    assert by_key["NET-001@camera:gate"]["text"]["fix"] == ["Check the cable"]
    assert by_key["SYS-001"]["text"] is None and by_key["SYS-001"]["state"] == "open"
    assert by_key["NET-001@camera:gate"]["text"]["scan"] == "scan-20261210-132702"
    # An older scan that found SYS-001 gives its text; the newest still wins for NET-001.
    older = app.paths.reports / "scan-20261209-101500" / "findings.json"
    older.write_text(json.dumps({"schema": "bi-doctor/findings", "finished": "2026-12-09T10:16:00",
        "findings": [{"key": "SYS-001", "summary": "Location is off"},
                     {"key": "NET-001@camera:gate", "summary": "old text"}]}), "utf-8")  # fmt: skip
    by_key = {
        f["key"]: f for f in json.loads(request(app, "GET", "/api/findings", h)[2])["findings"]
    }
    assert by_key["SYS-001"]["text"]["summary"] == "Location is off"
    assert by_key["SYS-001"]["text"]["scan"] == "scan-20261209-101500"
    assert by_key["NET-001@camera:gate"]["text"]["summary"] == "Gate lost its stream 40 times."


def fake_scan(monkeypatch, script):
    """bidoctor scan replaced by a small Python script; returns the commands asked for."""
    import sys

    from bidoctor.app import routes, scan_job

    asked = []

    def command(home, seconds):
        asked.append((home, seconds))
        return [sys.executable, "-c", script]

    monkeypatch.setattr(scan_job, "scan_command", command)
    routes._scan["job"] = None
    return asked


def wait_for_scan(app, h, timeout=20):
    end = time.time() + timeout
    while time.time() < end:
        s = json.loads(request(app, "GET", "/api/scan", h)[2])["scan"]
        if s and not s["running"]:
            return s
        time.sleep(0.1)
    raise AssertionError("the scan did not finish")


def test_a_scan_runs_with_its_progress_and_report(app, monkeypatch):
    report = app.paths.reports / "scan-20261210-160005" / "findings.html"
    script = (
        "print('... Reading Blue Iris settings', flush=True)\n"
        f"print('Full report: ' + {str(report)!r})\n"
        "print('Found 2 issues: 1 high')\n"
    )
    asked = fake_scan(monkeypatch, script)
    h = {SESSION_HEADER: session(app), "Origin": app.origin}
    assert json.loads(request(app, "GET", "/api/scan", h)[2]) == {"scan": None}
    status, _, body = request(app, "POST", "/api/scan", h, body={"seconds": 30})
    assert status == 200 and json.loads(body)["scan"]["running"] in (True, False)
    s = wait_for_scan(app, h)
    assert s["code"] == 0 and s["lines"][0] == "... Reading Blue Iris settings"
    assert s["report"] == "scan-20261210-160005/findings.html"
    assert asked == [(app.paths.root, 30)]
    request(app, "POST", "/api/scan", h, body={"network": False})
    wait_for_scan(app, h)
    assert asked[-1] == (app.paths.root, 0)


def test_one_scan_at_a_time_and_it_can_be_stopped(app, monkeypatch):
    fake_scan(monkeypatch, "import time\nprint('... waiting', flush=True)\ntime.sleep(30)")
    h = {SESSION_HEADER: session(app), "Origin": app.origin}
    assert request(app, "POST", "/api/scan", h, body={})[0] == 200
    second = request(app, "POST", "/api/scan", h, body={})
    assert second[0] == 409 and json.loads(second[2])["scan"]["running"]
    assert request(app, "POST", "/api/scan/stop", h, body={})[0] == 200
    s = wait_for_scan(app, h)
    assert s["stopped"] and s["code"] != 0
    assert request(app, "POST", "/api/scan/stop", h, body={})[0] == 409  # nothing running


def test_scan_options_are_checked_and_need_a_session(app, monkeypatch):
    asked = fake_scan(monkeypatch, "pass")
    h = {SESSION_HEADER: session(app), "Origin": app.origin}
    for bad in ({"seconds": 5}, {"seconds": 301}, {"seconds": "60"}, {"seconds": True}):
        assert request(app, "POST", "/api/scan", h, body=bad)[0] == 400, bad
    assert request(app, "POST", "/api/scan", {"Origin": app.origin}, body={})[0] == 403
    assert asked == []


def test_the_real_scan_command():
    from pathlib import Path

    from bidoctor.app.scan_job import scan_command

    home = Path(r"C:\ProgramData\bi-doctor")
    cmd = scan_command(home, 60)
    assert cmd[1:] == ["-I", "-X", "utf8", "-m", "bidoctor", "--home", str(home), "scan",
                       "--seconds", "60"]  # fmt: skip
    assert scan_command(home, 0)[-1] == "--no-network" and scan_command(home, None)[-1] == "scan"


@pytest.fixture
def blue_iris(monkeypatch):
    """Blue Iris's settings from the test fixture instead of this PC's registry."""
    from pathlib import Path

    from bidoctor.app import routes
    from bidoctor.discovery.registry import load_tree

    tree = load_tree(Path(__file__).parent / "fixtures" / "bi6" / "registry.json")
    monkeypatch.setattr(routes, "_read_tree", lambda: tree)


def test_setup_saves_tags_zip_code_and_clock_like_the_wizard(app, blue_iris):
    from bidoctor.core import config, timefmt

    h = {SESSION_HEADER: session(app), "Origin": app.origin}
    data = json.loads(request(app, "GET", "/api/setup", h)[2])
    keys = [c["key"] for c in data["cameras"]]
    assert "cam1" in keys and data["clock"] == "24h" and data["location"] is None
    body = {"connections": {"cam1": "wired", "cam-2": "wifi"}, "location": "90210", "clock": "12h"}
    status, _, out = request(app, "POST", "/api/setup", h, body=body)
    assert status == 200 and json.loads(out)["connections"]["cam1"] == "wired"
    cfg = config.load(app.paths)  # what bidoctor setup reads
    assert cfg.connections == {"cam1": "wired", "cam-2": "wifi"} and cfg.setup_done
    assert cfg.location.zip == "90210" and cfg.clock == "12h" and timefmt.current() == "12h"
    # Empty location keeps the saved one; "unknown" removes a tag.
    request(app, "POST", "/api/setup", h, body={"connections": {"cam1": "unknown"}, "location": ""})
    cfg = config.load(app.paths)
    assert cfg.connections == {"cam-2": "wifi"} and cfg.location.zip == "90210"


def test_setup_refuses_bad_answers_and_saves_nothing(app, blue_iris):
    from bidoctor.core import config

    h = {SESSION_HEADER: session(app), "Origin": app.origin}
    for bad in (
        {"connections": {"no-such-camera": "wired"}},
        {"connections": {"cam1": "fibre"}},
        {"connections": ["cam1"]},
        {"location": "00000"},
        {"location": "somewhere"},
        {"clock": "13h"},
    ):
        status, _, out = request(app, "POST", "/api/setup", h, body=bad)
        assert status == 400 and json.loads(out)["error"], bad
    assert config.load(app.paths) == config.Config()  # still the defaults, nothing written
    assert (
        request(app, "POST", "/api/setup", {SESSION_HEADER: h[SESSION_HEADER]}, body={})[0] == 403
    )


def test_without_a_location_blue_iris_s_is_saved(app, blue_iris):
    from bidoctor.core import config

    h = {SESSION_HEADER: session(app), "Origin": app.origin}
    data = json.loads(request(app, "GET", "/api/setup", h)[2])
    request(app, "POST", "/api/setup", h, body={"location": ""})
    loc = config.load(app.paths).location
    if data["blue_iris_location"]:
        assert loc.source == "blue-iris"
    else:
        assert loc is None


def test_notes_go_on_the_monitor_s_timeline(app):
    from bidoctor.monitor.store import Store, default_path

    h = {SESSION_HEADER: session(app), "Origin": app.origin}
    assert json.loads(request(app, "GET", "/api/notes", h)[2]) == {"notes": [], "monitor": False}
    assert request(app, "POST", "/api/notes", h, body={"text": "x"})[0] == 409  # no monitor
    with Store(default_path(app.paths)):
        pass  # the monitor's store exists
    status, _, out = request(app, "POST", "/api/notes", h, body={"text": " moved the AP "})
    assert status == 200 and json.loads(out)["notes"][0]["text"] == "moved the AP"
    when = time.strftime("%Y-%m-%dT%H:%M", time.localtime(time.time() - 3600))
    request(app, "POST", "/api/notes", h, body={"text": "new PoE switch", "time": when})
    texts = [n["text"] for n in json.loads(request(app, "GET", "/api/notes", h)[2])["notes"]]
    assert texts == ["moved the AP", "new PoE switch"]  # newest first
    future = time.strftime("%Y-%m-%d %H:%M", time.localtime(time.time() + 7200))
    for bad in (
        {"text": ""},
        {"text": "x" * 1001},
        {"text": "x", "time": "yesterday"},
        {"text": "x", "time": future},
    ):
        assert request(app, "POST", "/api/notes", h, body=bad)[0] == 400, bad


def test_polling_by_an_unused_tab_does_not_keep_the_server_up(app):
    from bidoctor.app.server import ACTIVE_HEADER

    token = session(app)
    now = [1000.0]
    app.clock = lambda: now[0]
    app.touch()
    now[0] += app.idle_seconds - 1
    request(app, "GET", "/api/status", {SESSION_HEADER: token})  # the minute poll, nobody there
    now[0] += 2
    assert app.idle()
    request(app, "GET", "/api/status", {SESSION_HEADER: token, ACTIVE_HEADER: "1"})  # in use
    assert not app.idle()


def test_it_does_not_stop_while_a_scan_runs(tmp_path):
    running = [True]
    a = App(Paths(tmp_path), {}, idle_seconds=0, busy=lambda: running[0])
    assert not a.idle()
    running[0] = False
    assert a.idle()
    a.stop_soon()  # a newer bi-doctor taking over stops it anyway
    running[0] = True
    assert a.idle()
    a.close()


def test_non_ascii_keys_and_tokens_are_refused_not_dropped(app):
    from urllib.parse import quote

    status, _, html = request(app, "GET", "/?key=" + quote("clé"))
    assert status == 200 and '"expired":true' in html
    assert request(app, "GET", "/api/status", {SESSION_HEADER: "jeton-\u00e9"})[0] == 403
    h = {"X-BiDoctor-Admin": "secr\u00e8t"}
    assert request(app, "POST", "/internal/key", h, body={})[0] == 403


def test_a_refused_request_closes_its_connection(app):
    _, headers, _ = request(app, "POST", "/api/echo", {"Origin": app.origin}, body={})
    assert headers.get("Connection", "").lower() == "close"


def test_only_well_formed_keys_are_taken_from_a_running_server():
    from bidoctor.app.server import KEY_FORMAT

    assert KEY_FORMAT.match("A" * 43) and not KEY_FORMAT.match("<script>")
    assert not KEY_FORMAT.match("x" * 10) and not KEY_FORMAT.match("a/b" * 15)


def test_a_scan_job_that_fails_unexpectedly_is_not_left_running(tmp_path, monkeypatch):
    import sys

    from bidoctor.app.scan_job import ScanJob

    job = ScanJob([sys.executable, "-c", "print('line')"], tmp_path)

    def boom(line):
        raise RuntimeError("bad line")

    monkeypatch.setattr(job, "_add", boom)
    job._run()
    assert not job.running and job.code == -1


def test_scripts_are_allowed_by_hash_only(tmp_path):
    import re

    from bidoctor.dashboard import page as dashboard_page

    a = App(Paths(tmp_path), {}, shell=page.shell, script_hashes=page.script_hashes())
    script_src = re.search(r"script-src ([^;]*);", a.csp).group(1)
    assert "'unsafe-inline'" not in script_src and script_src.count("'sha256-") == 2
    html = page.shell("t", False)
    for body in re.findall(r"<script>(.*?)</script>", html, re.S):  # what runs is what is hashed
        assert dashboard_page.script_hash(body) in script_src
    assert "script-src 'none'" in App(Paths(tmp_path), {}).csp  # nothing allowed by default
    a.close()


def test_the_dashboard_file_allows_only_its_own_script():
    import re

    from bidoctor.dashboard import page as dashboard_page

    html = dashboard_page.render({"generated_at": "2026-12-12T00:00:00+00:00"})
    script_src = re.search(r"script-src ([^;]*);", html).group(1)
    assert "'unsafe-inline'" not in script_src
    (body,) = re.findall(r"<script>(.*?)</script>", html, re.S)
    assert script_src == dashboard_page.script_hash(body)
