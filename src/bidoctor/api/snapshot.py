"""One read-only look at Blue Iris through its API: login, ``status`` and ``camlist``.

Used by ``bidoctor api-probe`` and, when credentials are saved, by ``bidoctor scan``.
Only read commands are sent. Nothing is changed in Blue Iris.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

from bidoctor.api.client import ApiError, BlueIrisApi


def _num(v: Any) -> float | None:
    try:
        return float(v) if v not in (None, "") else None
    except (TypeError, ValueError):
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
            return None if key not in d else bool(d[key])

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

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def camera(self, short_name: str) -> CameraState | None:
        for c in self.cameras:
            if c.short_name.lower() == short_name.lower():
                return c
        return None


# Fields of the 'status' answer, as documented in UI3 (ui3.js) for Blue Iris 5/6.
STATUS_KEYS = ("signal", "cxns", "cpu", "gpu", "mem", "memphys", "memload", "uptime", "profile")


def take_snapshot(api: BlueIrisApi) -> ApiSnapshot:
    try:
        session = api.login()
    except ApiError as exc:
        return ApiSnapshot(ok=False, error=str(exc))
    snap = ApiSnapshot(
        ok=True,
        admin=session.admin,
        server_version=str(session.data.get("version") or "") or None,
        system_name=None,  # deliberately not kept: it is often the owner's name
    )
    try:
        status = api.call("status")
        snap.commands["status"] = "ok"
        if isinstance(status, dict):
            snap.status = {k: status[k] for k in STATUS_KEYS if k in status}
    except ApiError as exc:
        snap.commands["status"] = str(exc)
    try:
        cams = api.call("camlist")
        snap.commands["camlist"] = "ok"
        if isinstance(cams, list):
            snap.cameras = [
                CameraState.from_api(c) for c in cams if isinstance(c, dict) and not is_group(c)
            ]
    except ApiError as exc:
        snap.commands["camlist"] = str(exc)
    api.logout()
    return snap
