"""Small, careful client for the Blue Iris JSON API (``POST /json``).

Login is the two-step challenge used by Blue Iris's own web UI: ask for a
session, then send ``md5("user:session:password")``. The password never leaves
this PC in clear text.

Blue Iris bans an address after a few failed logins (Settings > Web server >
Advanced), and a ban would also lock out phones on the same address. So this
client stops after two failed logins in a row and refuses to try again for 15
minutes. The state is kept in the data folder so separate runs respect it.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from bidoctor.core.paths import Paths
from bidoctor.core.secrets import Credentials

MAX_FAILURES = 2
# After MAX_FAILURES failed logins in a row, the waits before the next try: each further
# failure moves one step on, up to a day. Retrying every 15 minutes forever can still get
# this PC's address banned by Blue Iris (and lock out phones using the same address).
COOLDOWNS = (15 * 60, 60 * 60, 4 * 60 * 60, 24 * 60 * 60)
COOLDOWN_SECONDS = COOLDOWNS[0]  # the first wait (kept for older callers)
LOCK_FILE = "api-login.json"


class ApiError(Exception):
    pass


class Unreachable(ApiError):
    """The Blue Iris web server did not answer (off, another port, or stuck)."""


class LoginRefused(ApiError):
    """Blue Iris rejected the user name or password."""


class LoginPaused(ApiError):
    """bi-doctor is waiting before trying again, to avoid a Blue Iris ban."""


@dataclass
class LoginGuard:
    """Remembers failed logins across runs."""

    path: Path
    now: Any = time.time

    def _read(self) -> dict[str, Any]:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except OSError, ValueError:
            return {}
        if not isinstance(data, dict):
            return {}
        try:  # a damaged file must not block logins forever or crash the monitor
            return {"failures": int(data.get("failures", 0)), "last": float(data.get("last", 0))}
        except TypeError, ValueError:
            return {}

    def _write(self, data: dict[str, Any]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(f".{os.getpid()}.tmp")  # whole file or nothing
        tmp.write_text(json.dumps(data), encoding="utf-8")
        os.replace(tmp, self.path)

    @staticmethod
    def cooldown(failures: int) -> float:
        """Seconds to wait after ``failures`` failed logins in a row (0 below MAX_FAILURES)."""
        if failures < MAX_FAILURES:
            return 0.0
        return float(COOLDOWNS[min(failures - MAX_FAILURES, len(COOLDOWNS) - 1)])

    def next_try(self) -> float | None:
        """When the next login may be tried (UTC seconds), or None if it may be now."""
        data = self._read()
        wait = self.cooldown(int(data.get("failures", 0)))
        at = float(data.get("last", 0)) + wait
        return at if wait and at > self.now() else None

    def check(self) -> None:
        at = self.next_try()
        if at is None:
            return
        from datetime import datetime

        from bidoctor.core import timefmt

        failures = int(self._read().get("failures", 0))
        when = timefmt.stamp(datetime.fromtimestamp(at))
        raise LoginPaused(
            f"Login failed {failures} times in a row, so bi-doctor waits until {when} before "
            "trying again (each further failure waits longer, up to a day, to avoid a Blue "
            "Iris ban). Check the user name and password with 'bidoctor set-credentials', "
            "which also allows a try at once."
        )

    def failed(self) -> None:
        data = self._read()
        self._write({"failures": int(data.get("failures", 0)) + 1, "last": self.now()})

    def succeeded(self) -> None:
        if self.path.exists():
            self._write({"failures": 0, "last": self.now()})

    def reset(self) -> None:
        self.path.unlink(missing_ok=True)

    @contextlib.contextmanager
    def attempt(self, timeout: float = 30.0):
        """One login attempt at a time across processes (a scan and the monitor), so two
        attempts cannot both pass the check and use up more than MAX_FAILURES."""
        lock_path = self.path.with_suffix(".lock")
        lock_path.parent.mkdir(parents=True, exist_ok=True)
        with open(lock_path, "a+b") as f:  # noqa: SIM115
            try:
                import msvcrt
            except ImportError:  # not Windows: no other process to coordinate with here
                yield
                return
            deadline = time.monotonic() + timeout
            while True:
                try:
                    f.seek(0)
                    msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
                    break
                except OSError:
                    if time.monotonic() > deadline:
                        raise LoginPaused(
                            "Another bi-doctor process is logging in; try again."
                        ) from None
                    time.sleep(0.2)
            try:
                yield
            finally:
                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)


def _session_problem(reason: Any) -> bool:
    """Blue Iris says "Invalid session", "Session expired" or similar."""
    text = str(reason or "").lower()
    return "session" in text or "login" in text


def login_response(username: str, session: str, password: str) -> str:
    # Blue Iris's challenge format; MD5 is what the server expects, not our choice.
    return hashlib.md5(f"{username}:{session}:{password}".encode()).hexdigest()  # noqa: S324


@dataclass
class Session:
    session: str
    admin: bool
    data: dict[str, Any] = field(default_factory=dict)


LOOPBACK = frozenset({"127.0.0.1", "::1", "localhost"})
DIAGNOSTIC_COMMANDS = frozenset({"camlist", "status"})


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """A redirect would send the next request (with the session) somewhere else."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: ANN001, PLR0913
        raise urllib.error.HTTPError(req.full_url, code, "redirect refused", headers, fp)


MAX_ANSWER = 16 << 20  # bytes; camlist and status are a few kilobytes


class BlueIrisApi:
    def __init__(
        self,
        base_url: str,
        creds: Credentials,
        *,
        guard: LoginGuard | None = None,
        timeout: float = 10.0,
        opener: Any = None,
    ) -> None:
        host = urllib.parse.urlsplit(base_url).hostname
        if host not in LOOPBACK:
            # The login answer is a hash of the password: it must never leave this PC.
            raise ValueError(f"bi-doctor only talks to Blue Iris on this PC, not {host!r}")
        self.url = base_url.rstrip("/") + "/json"
        self.creds = creds
        self.guard = guard
        self.timeout = timeout
        # No proxy, even if Windows or the environment sets one: a proxy would see the login.
        self._open = (
            opener
            or urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect()).open
        )
        self.session: Session | None = None

    @classmethod
    def local(cls, port: int, creds: Credentials, paths: Paths | None = None, **kw: Any):
        guard = LoginGuard((paths or Paths.default()).data / LOCK_FILE)
        return cls(f"http://127.0.0.1:{port}", creds, guard=guard, **kw)

    def _post(self, body: dict[str, Any]) -> dict[str, Any]:
        req = urllib.request.Request(  # noqa: S310 - URL built from a fixed http scheme
            self.url,
            data=json.dumps(body).encode(),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with self._open(req, timeout=self.timeout) as resp:
                raw = resp.read(MAX_ANSWER + 1)
            if len(raw) > MAX_ANSWER:
                raise ApiError("Blue Iris sent an unexpectedly large answer.")
        except urllib.error.HTTPError as exc:
            raise ApiError(f"Blue Iris web server answered HTTP {exc.code}.") from None
        except (urllib.error.URLError, OSError) as exc:
            reason = getattr(exc, "reason", exc)
            raise Unreachable(
                f"Could not reach the Blue Iris web server at {self.url}: {reason}"
            ) from None
        try:
            data = json.loads(raw)
        except ValueError:
            raise ApiError("Blue Iris did not answer with JSON.") from None
        if not isinstance(data, dict):
            raise ApiError("Unexpected answer from Blue Iris.")
        return data

    def login(self) -> Session:
        if not self.guard:
            return self._login()
        with self.guard.attempt():
            return self._login()

    def _login(self) -> Session:
        if self.guard:
            self.guard.check()
        first = self._post({"cmd": "login"})
        sid = first.get("session")
        if not sid:
            raise ApiError("Blue Iris did not offer a login session.")
        answer = self._post(
            {
                "cmd": "login",
                "session": sid,
                "response": login_response(self.creds.username, sid, self.creds.password),
            }
        )
        if answer.get("result") != "success":
            if self.guard:
                self.guard.failed()
            data = answer.get("data")
            reason = (data.get("reason") if isinstance(data, dict) else None) or (
                "user name or password rejected"
            )
            raise LoginRefused(f"Blue Iris refused the login: {reason}.")
        if self.guard:
            self.guard.succeeded()
        data = answer.get("data")
        data = data if isinstance(data, dict) else {}
        self.session = Session(str(answer.get("session") or sid), bool(data.get("admin")), data)
        return self.session

    def call(self, cmd: str) -> Any:
        """Run one read-only diagnostic command (camlist or status) and return its data.
        Nothing else can be sent: other commands could change Blue Iris (6.1.6.0 added an
        admin `config` command that writes settings)."""
        if cmd not in DIAGNOSTIC_COMMANDS:
            raise ValueError(f"bi-doctor does not send the Blue Iris command {cmd!r}")
        for attempt in (1, 2):
            session = self.session or self.login()
            answer = self._post({"cmd": cmd, "session": session.session})
            if answer.get("result") == "success":
                return answer.get("data")
            data = answer.get("data")
            reason = (data.get("reason") if isinstance(data, dict) else None) or answer.get(
                "result"
            )
            # Sessions expire (Blue Iris restart, idle timeout). Log in again once; a
            # long-running monitor would otherwise fail every call until restarted.
            if attempt == 1 and _session_problem(reason):
                self.session = None
                continue
            raise ApiError(f"Blue Iris command '{cmd}' failed: {reason}.")
        raise ApiError(f"Blue Iris command '{cmd}' failed.")  # pragma: no cover

    def logout(self) -> None:
        if self.session:
            with contextlib.suppress(ApiError):
                self._post({"cmd": "logout", "session": self.session.session})
            self.session = None

    def __enter__(self) -> BlueIrisApi:
        return self

    def __exit__(self, *exc: object) -> None:
        self.logout()
