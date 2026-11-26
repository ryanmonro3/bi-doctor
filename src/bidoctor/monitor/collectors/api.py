"""Blue Iris web API collector: live frame rate, bitrate, health and storage.

Uses the saved limited Blue Iris user and keeps one session open (logging in every
15 seconds would fill the Blue Iris log). The client logs in again once if the
session expires, and the login guard stops after two refusals.
"""

from __future__ import annotations

from typing import Any

from bidoctor.api.client import ApiError
from bidoctor.api.snapshot import (
    STATUS_KEYS,
    ApiSnapshot,
    CameraState,
    is_group,
    parse_camlist,
    parse_status,
)
from bidoctor.monitor.runtime import Collector, Reading, Record
from bidoctor.monitor.store import Event
from bidoctor.monitor.summary import Sample, Series

DOWN_AFTER = 60.0  # seconds without signal before a camera counts as down
SLOW_EVERY = 300.0  # disks and folders


def _num(v: Any) -> float | None:
    try:
        return float(v) if v not in (None, "") else None
    except (TypeError, ValueError):
        return None


def _is_down(c: CameraState) -> bool:
    return c.enabled and not c.paused and bool(c.no_signal or c.online is False)


class ApiCollector(Collector):
    name = "api"
    interval = 15.0

    def __init__(self, api: Any) -> None:
        self.api = api
        self.down_since: dict[str, float] = {}
        self.reported_down: set[str] = set()
        self.no_signal: dict[str, int] = {}
        self.profile: int | None = None
        self.last_slow = 0.0
        self.last_up: dict[str, CameraState] = {}
        # When each camera was last seen in a valid camera list: a no-signal increase is
        # only known to have happened between that poll and this one.
        self.polled: dict[str, float] = {}
        # The latest poll as the scan's ApiSnapshot, for the monitor's checks. A camera that
        # has had no signal for less than DOWN_AFTER is shown as it was last seen up,
        # like the scan's recheck, so a normal reconnect is not reported.
        self.snapshot: ApiSnapshot | None = None
        self.snapshot_ts = 0.0

    def collect(self, now: float) -> list[Record]:
        """Both commands, each on its own: a failed status keeps the camera data, and the
        reverse. Only when both fail does the collector fail (and back off)."""
        out: list[Record] = []
        commands: dict[str, str] = {}
        shown: list[CameraState] = []
        status: dict = {}
        try:
            raws = self.api.call("camlist")
            parse_camlist(raws)  # shape check: a list
            for raw in raws:
                if isinstance(raw, dict) and raw.get("optionValue") and not is_group(raw):
                    c = CameraState.from_api(raw)
                    out += self._camera(c, raw, now)
                    shown.append(self._as_shown(c))
            commands["camlist"] = "ok"
        except ApiError as exc:
            commands["camlist"] = str(exc)
        try:
            status = parse_status(self.api.call("status"))
            out += self._status(status, now)
            commands["status"] = "ok"
        except ApiError as exc:
            commands["status"] = str(exc)
        if all(v != "ok" for v in commands.values()):
            err = commands.get("camlist") or "no answer"
            self.snapshot = ApiSnapshot(ok=False, error=err, commands=commands)
            self.snapshot_ts = now
            raise ApiError(err)
        self.snapshot = self._snapshot(shown, status, commands, now)
        self.snapshot_ts = now
        return out

    def _as_shown(self, c: CameraState) -> CameraState:
        key = f"camera:{c.short_name.lower()}"
        if not _is_down(c):
            self.last_up[key] = c
            return c
        if key in self.reported_down:
            return c
        return self.last_up.get(key, c)

    def _snapshot(
        self, cams: list[CameraState], status: dict, commands: dict[str, str], now: float
    ) -> ApiSnapshot:
        session = getattr(self.api, "session", None)
        data = getattr(session, "data", None) or {}
        return ApiSnapshot(
            ok=True,
            admin=getattr(session, "admin", None),
            server_version=str(data.get("version") or "") or None,
            cameras=cams,
            status={k: status[k] for k in STATUS_KEYS if k in status},
            commands=dict(commands),
            observed={k: now for k, v in commands.items() if v == "ok"},
        )

    def _camera(self, c: CameraState, raw: dict, now: float) -> list[Record]:
        key = f"camera:{c.short_name.lower()}"
        out: list[Record] = []
        for field, metric, unit in (
            ("FPS", "fps", "fps"),
            ("BPS", "bps", "B/s"),
            ("BPS2", "bps2", "B/s"),
        ):
            v = _num(raw.get(field))
            if v is not None and c.enabled:
                out.append(Reading(Series("api", key, metric, unit), now, v))
        # Down only after DOWN_AFTER seconds, so a normal reconnect is not reported.
        if _is_down(c):
            since = self.down_since.setdefault(key, now)
            if now - since >= DOWN_AFTER and key not in self.reported_down:
                self.reported_down.add(key)
                out.append(Event(int(since), "api", "camera_down", key, {"error": c.error}))
        else:
            since = self.down_since.pop(key, None)
            if key in self.reported_down:
                self.reported_down.discard(key)
                out.append(Event(int(now), "api", "camera_up", key, {"down_s": round(now - since)}))
        # Blue Iris's no-signal counter since it started; a smaller value means it restarted.
        if c.no_signal_count is not None:
            before = self.no_signal.get(key)
            if before is not None and c.no_signal_count > before:
                prev = self.polled.get(key)
                out.append(
                    Event(int(now), "api", "no_signal_count", key,
                          {"count": c.no_signal_count, "added": c.no_signal_count - before,
                           "from": int(prev) if prev else None, "to": int(now)})
                )  # fmt: skip
            self.no_signal[key] = c.no_signal_count
        self.polled[key] = now
        return out

    def _status(self, s: dict, now: float) -> list[Record]:
        out: list[Record] = []
        cpu = _num(s.get("cpu"))
        if cpu is not None:
            out.append(Reading(Series("api", "process:blueiris", "cpu_pct", "%"), now, cpu))
        ram = _num(s.get("ram"))  # bytes, as a string of digits
        if ram is not None:
            out.append(Reading(Series("api", "process:blueiris", "mem_mb", "MB"), now, ram / 2**20))
        profile = _num(s.get("profile"))
        if profile is not None:
            p = int(profile)
            if self.profile is not None and p != self.profile:
                out.append(
                    Event(int(now), "api", "profile_changed", "", {"old": self.profile, "new": p})
                )
            self.profile = p
        if now - self.last_slow >= SLOW_EVERY:
            self.last_slow = now
            out += self._storage(s, int(now) // 60 * 60)
        return out

    @staticmethod
    def _storage(s: dict, ts: int) -> list[Record]:
        out: list[Record] = []

        def sample(key: str, metric: str, unit: str, v: float | None) -> None:
            if v is not None:
                out.append(Sample(Series("api", key, metric, unit), ts, 1, v, v, v, v))

        for d in s.get("disks") or []:
            if not isinstance(d, dict) or not d.get("disk"):
                continue
            key = f"drive:{str(d['disk']).lower()}"
            free, alloc, used = (_num(d.get(k)) for k in ("free", "allocated", "used"))
            sample(key, "free_mb", "MB", free)
            if None not in (free, alloc, used):
                sample(key, "over_mb", "MB", free - (alloc - used))  # Blue Iris's own figure
        for f in s.get("folders") or []:
            if isinstance(f, dict) and f.get("name"):
                key = f"folder:{str(f['name']).lower()}"
                sample(key, "used_mb", "MB", _num(f.get("used")))
                sample(key, "age_h", "h", _num(f.get("age")))
        return out

    def stop(self) -> None:
        logout = getattr(self.api, "logout", None)
        if logout:
            logout()

    def state(self) -> dict[str, Any]:
        return {"profile": self.profile, "no_signal": self.no_signal}

    def restore(self, state: dict[str, Any]) -> None:
        if isinstance(state.get("profile"), int):
            self.profile = state["profile"]
        if isinstance(state.get("no_signal"), dict):
            self.no_signal = {str(k): int(v) for k, v in state["no_signal"].items()}
