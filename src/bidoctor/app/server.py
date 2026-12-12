"""The bi-doctor app's local web server (design: docs/design/0.4-app.md).

It runs only while the app is in use: started by ``bidoctor app`` (the Start menu entry,
elevated, because bi-doctor's data is for administrators), it listens on 127.0.0.1 on a
random port and stops after IDLE_SECONDS without a request.

Any program or web page on this PC can reach a port on 127.0.0.1, so every request is
checked, and none of the checks rely on the address alone:

* **Host** must be ``127.0.0.1:<port>`` exactly, which defeats DNS rebinding (a web page
  whose name is pointed at 127.0.0.1 sends its own name).
* **A one-time launch key** in the first URL is exchanged for a session token. The key
  works once and only for KEY_SECONDS, so a URL left in the browser history is useless.
* **The session token travels in a request header**, never in a cookie: browsers send
  a 127.0.0.1 cookie to every port on 127.0.0.1, including one another user's program
  listens on. The page keeps the token in the tab's session storage, which browsers
  separate by port. A custom header also means another site cannot make the browser
  send an authorised request (that would need CORS, which this server never allows).
* **Origin**, when the browser sends one, must be this server's.

The launch key for a second start is asked for with a secret kept in the admin-only data
folder (STATE_FILE), so only an administrator's ``bidoctor app`` can get one.
"""

from __future__ import annotations

import contextlib
import hmac
import json
import os
import re
import secrets
import threading
import time
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

from bidoctor import build
from bidoctor.core.paths import Paths

IDLE_SECONDS = 20 * 60  # the open page asks for the status every minute, so this is "closed"
KEY_SECONDS = 120  # a launch key must be used this soon
STATE_FILE = "app.json"  # port, process and admin secret of the running server
SESSION_HEADER = "X-BiDoctor-Session"
# Sent by the page only when someone used it in the last minute (keys, mouse, clicks);
# polling by a tab left open does not count, so the server still stops when unused.
ACTIVE_HEADER = "X-BiDoctor-Active"
KEY_FORMAT = re.compile(r"^[A-Za-z0-9_-]{30,64}$")  # launch keys and session tokens
ADMIN_HEADER = "X-BiDoctor-Admin"
MAX_BODY = 64 * 1024
# {scripts}: hashes of the page's own scripts (``App(script_hashes=...)``); no
# 'unsafe-inline' for scripts.
CSP = (
    "default-src 'none'; script-src {scripts}; style-src 'unsafe-inline'; "
    "connect-src 'self'; img-src data: blob:; base-uri 'none'; form-action 'none'; "
    "frame-ancestors 'none'"
)

Route = Callable[["App", dict[str, Any]], tuple[int, Any]]


class _Server(ThreadingHTTPServer):
    daemon_threads = True

    def handle_error(self, request: Any, client_address: Any) -> None:
        pass  # a browser that hangs up mid-request; nothing to print it to under pythonw


class App:
    """The server and its sessions. ``routes`` maps (method, path) to a function that
    gets the parsed JSON body (or the query for GET) and returns (status, JSON value)."""

    def __init__(
        self,
        paths: Paths,
        routes: dict[tuple[str, str], Route] | None = None,
        *,
        shell: Callable[[str | None, bool], str] | None = None,
        port: int = 0,
        idle_seconds: float = IDLE_SECONDS,
        clock: Callable[[], float] = time.time,
        on_session: Callable[[], None] | None = None,
        busy: Callable[[], bool] | None = None,
        script_hashes: tuple[str, ...] = (),
    ) -> None:
        self.paths = paths
        self.routes = dict(routes or {})
        self.shell = shell or _plain_shell
        self.idle_seconds = idle_seconds
        self.clock = clock
        self.on_session = on_session  # a launch key was used
        self.busy = busy or (lambda: False)  # work that must finish first (a scan)
        self.csp = CSP.format(scripts=" ".join(script_hashes) or "'none'")
        self.admin_secret = secrets.token_urlsafe(32)
        self._keys: dict[str, float] = {}  # launch key -> when it was made
        self._sessions: set[str] = set()
        self._lock = threading.Lock()
        self.last_request = clock()
        self.stopping = False
        self.httpd = _Server(("127.0.0.1", port), _handler(self))
        self.port = int(self.httpd.server_address[1])
        self.origin = f"http://127.0.0.1:{self.port}"

    # ---- keys and sessions --------------------------------------------------------

    def new_key(self) -> str:
        key = secrets.token_urlsafe(32)
        with self._lock:
            now = self.clock()
            self._keys = {k: t for k, t in self._keys.items() if now - t < KEY_SECONDS}
            self._keys[key] = now
        return key

    def url(self, key: str) -> str:
        return f"{self.origin}/?key={key}"

    def take_key(self, key: str) -> str | None:
        """A new session token for a valid, unused launch key; the key is used up."""
        token = None
        with self._lock:
            now = self.clock()
            for k, made in list(self._keys.items()):
                if _same(k, key):
                    del self._keys[k]
                    if now - made < KEY_SECONDS:
                        token = secrets.token_urlsafe(32)
                        self._sessions.add(token)
                    break
        if token and self.on_session:
            with contextlib.suppress(OSError):  # tidying only
                self.on_session()
        return token

    def has_session(self, token: str | None) -> bool:
        if not token:
            return False
        with self._lock:
            return any(_same(t, token) for t in self._sessions)

    # ---- running ------------------------------------------------------------------

    def touch(self) -> None:
        self.last_request = self.clock()

    def idle(self) -> bool:
        if self.stopping:
            return True
        return self.clock() - self.last_request >= self.idle_seconds and not self.busy()

    def stop_soon(self) -> None:
        """Stop at the next idle check (a newer bi-doctor is taking over)."""
        self.stopping = True

    def serve_until_idle(self, check_every: float = 5.0) -> None:
        """Serve until IDLE_SECONDS pass without a request, then stop."""
        t = threading.Thread(target=self.httpd.serve_forever, kwargs={"poll_interval": 0.5})
        t.daemon = True
        t.start()
        try:
            while not self.idle():
                time.sleep(check_every)
        finally:
            self.httpd.shutdown()
            self.httpd.server_close()
            t.join(5)

    def close(self) -> None:
        self.httpd.server_close()

    # ---- the state file (admin-only data folder) ----------------------------------

    def state_path(self) -> Path:
        return self.paths.data / STATE_FILE

    def write_state(self) -> None:
        p = self.state_path()
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_name(p.name + ".tmp")
        state = {"port": self.port, "pid": os.getpid(), "secret": self.admin_secret,
                 "build": build.describe()}  # fmt: skip
        tmp.write_text(json.dumps(state), "utf-8")
        os.replace(tmp, p)

    def remove_state(self) -> None:
        p = self.state_path()
        try:
            state = json.loads(p.read_text("utf-8"))
        except OSError, ValueError:
            return
        if isinstance(state, dict) and state.get("secret") == self.admin_secret:
            p.unlink(missing_ok=True)  # only our own: a newer server may have replaced it


def _same(a: str, b: str) -> bool:
    """Constant-time comparison that also takes non-ASCII text (and says no)."""
    return hmac.compare_digest(a.encode("utf-8"), b.encode("utf-8"))


def read_state(paths: Paths) -> dict[str, Any] | None:
    try:
        state = json.loads((paths.data / STATE_FILE).read_text("utf-8"))
    except OSError, ValueError:
        return None
    if not isinstance(state, dict) or not isinstance(state.get("port"), int):
        return None
    if not isinstance(state.get("secret"), str):
        return None
    return state


def ask_running_server(
    state: dict[str, Any], timeout: float = 3.0, path: str = "/internal/key"
) -> str | None:
    """A launch key from a server that is already running, or None if it is not. With
    ``path="/internal/stop"``: ask it to stop ("stopping" if it will)."""
    import http.client

    conn = http.client.HTTPConnection("127.0.0.1", state["port"], timeout=timeout)
    try:
        conn.request(
            "POST", path, body=b"{}",
            headers={"Host": f"127.0.0.1:{state['port']}", ADMIN_HEADER: state["secret"],
                     "Content-Type": "application/json"},
        )  # fmt: skip
        resp = conn.getresponse()
        data = json.loads(resp.read() or b"{}") if resp.status == 200 else {}
    except OSError, ValueError:
        return None
    finally:
        conn.close()
    key = data.get("key") if isinstance(data, dict) else None
    if key == "stopping" and path == "/internal/stop":
        return key
    return key if isinstance(key, str) and KEY_FORMAT.match(key) else None


def same_build(state: dict[str, Any]) -> bool:
    """The running server is this bi-doctor (not one left running from before an update)."""
    return state.get("build") == build.describe()


def _plain_shell(token: str | None, expired: bool) -> str:
    return "<!doctype html><title>bi-doctor</title><p>bi-doctor</p>"


SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-store",
    "X-Frame-Options": "DENY",
    "Cross-Origin-Resource-Policy": "same-origin",
    "Cross-Origin-Opener-Policy": "same-origin",
}


def _handler(app: App) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        timeout = 30

        def version_string(self) -> str:
            return "bi-doctor"  # no Python or version details

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            pass  # nothing to a console (pythonw has none) and no request log on disk

        def do_GET(self) -> None:  # noqa: N802
            self._handle("GET")

        def do_POST(self) -> None:  # noqa: N802
            self._handle("POST")

        def do_PUT(self) -> None:  # noqa: N802
            self._send(405, {"error": "method not allowed"})

        do_DELETE = do_PATCH = do_PUT  # noqa: N815

        # ---- checks ---------------------------------------------------------------

        def _handle(self, method: str) -> None:
            if self.headers.get("Host") != f"127.0.0.1:{app.port}":
                return self._send(403, {"error": "wrong host"})
            origin = self.headers.get("Origin")
            if origin is not None and origin != app.origin:
                return self._send(403, {"error": "wrong origin"})
            url = urlsplit(self.path)
            if method == "POST" and url.path in ("/internal/key", "/internal/stop"):
                return self._internal(url.path, origin)
            if method == "GET" and url.path == "/":
                return self._shell(parse_qs(url.query))
            route = app.routes.get((method, url.path))
            if route is None:
                return self._send(404, {"error": "not found"})
            if not app.has_session(self.headers.get(SESSION_HEADER)):
                return self._send(403, {"error": "no session"})
            if method == "POST":
                if origin is None:  # browsers send Origin with every POST from a page
                    return self._send(403, {"error": "no origin"})
                body = self._body()
                if body is None:
                    return self._send(400, {"error": "the request must be a JSON object"})
                args = body
            else:
                args = {k: v[-1] for k, v in parse_qs(url.query).items()}
            if self.headers.get(ACTIVE_HEADER) == "1" or method == "POST":
                app.touch()
            try:
                status, value = route(app, args)
            except Exception as exc:  # noqa: BLE001 - shown in the page, server keeps running
                import sqlite3

                text = f"{type(exc).__name__}: {exc}"
                if isinstance(exc, sqlite3.DatabaseError):
                    text = (f"The monitor's data could not be read ({exc}). The monitor checks "
                            "it when it starts and moves a damaged file aside.")  # fmt: skip
                status, value = 500, {"error": text}
            self._send(status, value)

        def _internal(self, path: str, origin: str | None) -> None:
            secret = self.headers.get(ADMIN_HEADER) or ""
            if origin is not None or not _same(secret, app.admin_secret):
                return self._send(403, {"error": "not allowed"})
            if path == "/internal/stop":
                app.stop_soon()
                return self._send(200, {"key": "stopping"})
            app.touch()
            self._send(200, {"key": app.new_key()})

        def _shell(self, query: dict[str, list[str]]) -> None:
            key = (query.get("key") or [""])[-1]
            token = app.take_key(key) if key else None
            if token:
                app.touch()
            html = app.shell(token, bool(key) and token is None)
            self._send(200, html, "text/html; charset=utf-8")

        def _drain(self) -> None:
            if getattr(self, "_read", False):
                return
            self._read = True
            try:
                n = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                return
            if 0 < n <= MAX_BODY:
                with contextlib.suppress(OSError):
                    self.rfile.read(n)

        def _body(self) -> dict[str, Any] | None:
            if "application/json" not in (self.headers.get("Content-Type") or ""):
                return None
            try:
                n = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                return None
            if not 0 <= n <= MAX_BODY:
                return None
            self._read = True
            try:
                data = json.loads(self.rfile.read(n) or b"{}")
            except ValueError:
                return None
            return data if isinstance(data, dict) else None

        def _send(self, status: int, value: Any, ctype: str = "application/json") -> None:
            if isinstance(value, str) and not ctype.startswith("application/json"):
                body = value.encode("utf-8")
            else:
                body = json.dumps(value, separators=(",", ":")).encode("utf-8")
                ctype = "application/json; charset=utf-8"
            if status >= 400:  # anything refused: a body may be left unread
                self._drain()  # read it, or Windows resets the connection before the answer
                self.close_connection = True
            self.send_response(status)
            self.send_header("Content-Security-Policy", app.csp)
            for k, v in SECURITY_HEADERS.items():
                self.send_header(k, v)
            self.send_header("Content-Type", ctype)
            if self.close_connection:
                self.send_header("Connection", "close")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    return Handler
