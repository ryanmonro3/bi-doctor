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
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from bidoctor.core.paths import Paths
from bidoctor.core.secrets import Credentials

MAX_FAILURES = 2
COOLDOWN_SECONDS = 15 * 60
LOCK_FILE = "api-login.json"


class ApiError(Exception):
    pass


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
            return json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def _write(self, data: dict[str, Any]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(data), encoding="utf-8")

    def check(self) -> None:
        data = self._read()
        if int(data.get("failures", 0)) < MAX_FAILURES:
            return
        wait = float(data.get("last", 0)) + COOLDOWN_SECONDS - self.now()
        if wait > 0:
            raise LoginPaused(
                f"Login failed {data.get('failures')} times, so bi-doctor is waiting "
                f"{wait / 60:.0f} more minutes before trying again (to avoid a Blue Iris ban). "
                "Check the user name and password with 'bidoctor set-credentials'."
            )

    def failed(self) -> None:
        data = self._read()
        self._write({"failures": int(data.get("failures", 0)) + 1, "last": self.now()})

    def succeeded(self) -> None:
        if self.path.exists():
            self._write({"failures": 0, "last": self.now()})

    def reset(self) -> None:
        self.path.unlink(missing_ok=True)


def login_response(username: str, session: str, password: str) -> str:
    # Blue Iris's challenge format; MD5 is what the server expects, not our choice.
    return hashlib.md5(f"{username}:{session}:{password}".encode()).hexdigest()  # noqa: S324


@dataclass
class Session:
    session: str
    admin: bool
    data: dict[str, Any] = field(default_factory=dict)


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
        self.url = base_url.rstrip("/") + "/json"
        self.creds = creds
        self.guard = guard
        self.timeout = timeout
        self._open = opener or urllib.request.urlopen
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
                raw = resp.read()
        except urllib.error.HTTPError as exc:
            raise ApiError(f"Blue Iris web server answered HTTP {exc.code}.") from None
        except (urllib.error.URLError, OSError) as exc:
            reason = getattr(exc, "reason", exc)
            raise ApiError(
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
            reason = (answer.get("data") or {}).get("reason") or "user name or password rejected"
            raise LoginRefused(f"Blue Iris refused the login: {reason}.")
        if self.guard:
            self.guard.succeeded()
        data = answer.get("data") or {}
        self.session = Session(str(answer.get("session") or sid), bool(data.get("admin")), data)
        return self.session

    def call(self, cmd: str, **params: Any) -> Any:
        session = self.session or self.login()
        body = {"cmd": cmd, "session": session.session, **params}
        answer = self._post(body)
        if answer.get("result") != "success":
            reason = (answer.get("data") or {}).get("reason") or answer.get("result")
            raise ApiError(f"Blue Iris command '{cmd}' failed: {reason}.")
        return answer.get("data")

    def logout(self) -> None:
        if self.session:
            with contextlib.suppress(ApiError):
                self._post({"cmd": "logout", "session": self.session.session})
            self.session = None

    def __enter__(self) -> BlueIrisApi:
        return self

    def __exit__(self, *exc: object) -> None:
        self.logout()
