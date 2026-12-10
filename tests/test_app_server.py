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
