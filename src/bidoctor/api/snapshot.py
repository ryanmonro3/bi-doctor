"""One read-only look at Blue Iris through its API: login, ``status`` and ``camlist``.

Used by ``bidoctor api-probe`` and, when credentials are saved, by ``bidoctor scan``.
Only read commands are sent. Nothing is changed in Blue Iris.
"""

from __future__ import annotations

import math
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from typing import Any

from bidoctor.api.client import ApiError, BlueIrisApi, LoginPaused, LoginRefused


def _num(v: Any) -> float | None:
    """A finite number, or None when the value is missing, not a number, NaN or infinite."""
    if v is None or v == "" or isinstance(v, bool):
        return None
    try:
        x = float(v)
    except TypeError, ValueError:
        return None
    return x if math.isfinite(x) else None


def _flag(v: Any) -> bool | None:
    """Blue Iris flags are JSON booleans (older builds: 0/1). Anything else is unknown."""
    if isinstance(v, bool):
        return v
    if isinstance(v, int) and v in (0, 1):
        return bool(v)
    return None


@dataclass(frozen=True)
class CameraState:
    short_name: str
    display_name: str
    enabled: bool
    online: bool | None
    no_signal: bool | None
    paused: bool | None
    fps: float | None
    no_signal_count: int | None
    error: str | None

    @classmethod
    def from_api(cls, d: dict[str, Any]) -> CameraState:
        def flag(key: str) -> bool | None:
            return _flag(d.get(key))  # missing or of another type: unknown, not False

        nns = _num(d.get("nNoSignal"))
        err = d.get("error")
        return cls(
            short_name=str(d.get("optionValue", "")),
            display_name=str(d.get("optionDisplay") or d.get("optionValue", "")),
            enabled=bool(d.get("isEnabled", True)),
            online=flag("isOnline"),
            no_signal=flag("isNoSignal"),
            paused=flag("isPaused"),
            fps=_num(d.get("FPS")),
            no_signal_count=int(nns) if nns is not None else None,
            error=str(err) if err else None,
        )


def is_group(d: dict[str, Any]) -> bool:
    """Groups have a ``group`` list and cycles start with '@' (same test as UI3)."""
    return bool(d.get("group")) or str(d.get("optionValue", "")).startswith("@")


@dataclass
class ApiSnapshot:
    ok: bool
    admin: bool | None = None
    server_version: str | None = None
    system_name: str | None = None
    cameras: list[CameraState] = field(default_factory=list)
    status: dict[str, Any] = field(default_factory=dict)
    commands: dict[str, str] = field(default_factory=dict)  # cmd -> "ok" or error text
    error: str | None = None
    # The saved user name or password was refused, or bi-doctor is waiting after refusals
    # (not: the web server could not be reached).
    login_failed: bool = False
    # Cameras that had no signal at the first look but came back on a recheck:
    # display name -> seconds until they were seen again.
    recovered: dict[str, float] = field(default_factory=dict)
    # When each command was answered (UTC seconds), for freshness.
    observed: dict[str, float] = field(default_factory=dict)

    @property
    def cameras_ok(self) -> bool:
        """A valid camera list was received (possibly empty)."""
        return self.commands.get("camlist") == "ok"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def camera(self, short_name: str) -> CameraState | None:
        for c in self.cameras:
            if c.short_name.lower() == short_name.lower():
                return c
        return None


# Fields of the 'status' answer, as documented in UI3 (ui3.js) for Blue Iris 5/6.
STATUS_KEYS = ("signal", "cxns", "cpu", "gpu", "mem", "memphys", "memload", "uptime", "profile")
# The storage lists in it, with the fields kept (names, sizes, ages): DB-003 compares a
# folder's "used" with the files on disk.
STORAGE_FIELDS = {
    "folders": ("name", "used", "age", "size"),
    "disks": ("disk", "free", "allocated", "used", "total"),
}


def keep_status(status: dict[str, Any]) -> dict[str, Any]:
    """The parts of a status answer bi-doctor keeps."""
    out = {k: status[k] for k in STATUS_KEYS if k in status}
    for key, fields in STORAGE_FIELDS.items():
        items = status.get(key)
        if isinstance(items, list):
            out[key] = [{f: d[f] for f in fields if f in d} for d in items if isinstance(d, dict)]
    return out


def _down(c: CameraState) -> bool:
    return c.enabled and not c.paused and bool(c.no_signal or c.online is False)


class BadAnswer(ApiError):
    """Blue Iris answered "success" but the data has the wrong shape."""


def parse_camlist(data: Any) -> list[CameraState]:
    """Cameras from a camlist answer. Raises BadAnswer unless it is a list; an empty list
    is a valid answer (this user may see no cameras), not proof that there are none."""
    if not isinstance(data, list):
        raise BadAnswer("camlist did not return a list")
    return [
        CameraState.from_api(c)
        for c in data
        if isinstance(c, dict) and c.get("optionValue") and not is_group(c)
    ]


def parse_status(data: Any) -> dict[str, Any]:
    if not isinstance(data, dict):
        raise BadAnswer("status did not return an object")
    return data


def _cameras(api: BlueIrisApi) -> list[CameraState]:
    return parse_camlist(api.call("camlist"))


def _recheck(
    api: BlueIrisApi,
    snap: ApiSnapshot,
    seconds: float,
    step: float,
    sleep: Callable[[float], None],
    say: Callable[[str], None],
) -> None:
    """Look again at cameras that had no signal, so a short reconnect is not reported.

    Blue Iris shows "no signal" for the few seconds to a minute it takes to reconnect
    a camera. A single look can land in that gap. Cameras that come back within
    ``seconds`` are listed in ``snap.recovered`` with the time they took.
    """
    down = {c.short_name for c in snap.cameras if _down(c)}
    if not down or seconds <= 0:
        return
    say(f"{len(down)} camera(s) had no signal; checking again for up to {seconds:.0f} seconds")
    waited = 0.0
    while down and waited < seconds:
        sleep(step)
        waited += step
        try:
            fresh = {c.short_name: c for c in _cameras(api)}
        except ApiError:
            return
        snap.cameras = [fresh.get(c.short_name, c) for c in snap.cameras]
        for name in list(down):
            c = fresh.get(name)
            if c and not _down(c):
                snap.recovered[c.display_name] = waited
                down.discard(name)


def is_login_failure(exc: BaseException) -> bool:
    """Blue Iris refused the saved login, or bi-doctor waits after refusals."""
    return isinstance(exc, LoginRefused | LoginPaused)


def take_snapshot(
    api: BlueIrisApi,
    *,
    recheck_seconds: float = 0,
    recheck_step: float = 15,
    sleep: Callable[[float], None] = time.sleep,
    say: Callable[[str], None] = lambda _msg: None,
) -> ApiSnapshot:
    try:
        session = api.login()
    except ApiError as exc:
        return ApiSnapshot(ok=False, error=str(exc), login_failed=is_login_failure(exc))
    snap = ApiSnapshot(
        ok=True,
        admin=session.admin,
        server_version=str(session.data.get("version") or "") or None,
        system_name=None,  # deliberately not kept: it is often the owner's name
    )
    # Each command stands alone: a failed status keeps the camera list, and the reverse.
    try:
        status = parse_status(api.call("status"))
        snap.status = keep_status(status)
        snap.commands["status"] = "ok"
        snap.observed["status"] = time.time()
    except ApiError as exc:
        snap.commands["status"] = str(exc)
    try:
        snap.cameras = _cameras(api)
        snap.commands["camlist"] = "ok"
        snap.observed["camlist"] = time.time()
    except ApiError as exc:
        snap.commands["camlist"] = str(exc)
    else:
        _recheck(api, snap, recheck_seconds, recheck_step, sleep, say)
    api.logout()
    return snap
