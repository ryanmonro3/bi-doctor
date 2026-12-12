"""Blue Iris web API collector: live frame rate, bitrate, health and storage.

Uses the saved limited Blue Iris user and keeps one session open (logging in every
15 seconds would fill the Blue Iris log). The client logs in again once if the
session expires, and the login guard stops after two refusals.
"""

from __future__ import annotations

import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from bidoctor.api.client import ApiError, Unreachable
from bidoctor.api.snapshot import (
    STATUS_KEYS,
    ApiSnapshot,
    CameraState,
    is_group,
    is_login_failure,
    parse_camlist,
    parse_status,
)
from bidoctor.monitor.runtime import Collector, Reading, Record
from bidoctor.monitor.store import Event
from bidoctor.monitor.summary import Sample, Series

DOWN_AFTER = 60.0  # seconds without signal before a camera counts as down
# Longest gap between two looks that still counts as watching continuously (3 polls). A
# longer gap (failed polls, camera missing from the list) restarts the 60 seconds.
MAX_GAP = 45.0
SLOW_EVERY = 300.0  # disks and folders


def _num(v: Any) -> float | None:
    try:
        return float(v) if v not in (None, "") else None
    except TypeError, ValueError:
        return None


def _observe(c: CameraState) -> str:
    """What one look shows: disabled, paused, no_signal, healthy, or unknown (no flags)."""
    if not c.enabled:
        return "disabled"
    if c.paused is True:
        return "paused"
    if c.no_signal is True or c.online is False:
        return "no_signal"
    if c.no_signal is False or c.online is True:
        return "healthy"
    return "unknown"


def _uptime(v: Any) -> int | None:
    """Blue Iris's uptime ("d:hh:mm:ss" or shorter, or a number) as a number that only
    grows while Blue Iris runs; None when it cannot be read."""
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return int(v) if v >= 0 else None
    if not isinstance(v, str) or not re.fullmatch(r"\d+(:\d+){0,3}", v.strip()):
        return None
    total = 0
    for part, scale in zip(reversed(v.strip().split(":")), (1, 60, 3600, 86400), strict=False):
        total += int(part) * scale
    return total


@dataclass
class _Track:
    """One camera's state: healthy, pending (no signal, not yet DOWN_AFTER), down
    (reported), paused, disabled, or unobservable (not seen, or no flags to judge)."""

    state: str = "unobservable"
    since_wall: float = 0.0  # when the pending or down period started
    since_mono: float = 0.0
    seen_mono: float | None = None  # the last look at this camera


class ApiCollector(Collector):
    name = "api"
    interval = 15.0

    def __init__(self, api: Any, clock: Callable[[], float] = time.monotonic) -> None:
        self.api = api
        self.clock = clock  # elapsed time; the wall clock can jump
        self.tracks: dict[str, _Track] = {}
        self.no_signal: dict[str, int] = {}
        self.uptime: int | None = None  # to notice a Blue Iris restart
        self.version: str | None = None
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
        self.web_down_since: float | None = None  # the web server stopped answering

    def collect(self, now: float) -> list[Record]:
        """Both commands, each on its own: a failed status keeps the camera data, and the
        reverse. Only when both fail does the collector fail (and back off)."""
        out: list[Record] = []
        commands: dict[str, str] = {}
        shown: list[CameraState] = []
        status: dict = {}
        mono = self.clock()
        # Status first: it tells whether Blue Iris restarted, which resets its counters.
        login_failed = False
        unreachable = False
        try:
            status = parse_status(self.api.call("status"))
            self._check_restart(status)
            out += self._status(status, now)
            commands["status"] = "ok"
        except ApiError as exc:
            commands["status"] = str(exc)
            login_failed = is_login_failure(exc)
            unreachable = isinstance(exc, Unreachable)
        try:
            raws = self.api.call("camlist")
            parse_camlist(raws)  # shape check: a list
            seen: set[str] = set()
            for raw in raws:
                if isinstance(raw, dict) and raw.get("optionValue") and not is_group(raw):
                    c = CameraState.from_api(raw)
                    seen.add(f"camera:{c.short_name.lower()}")
                    out += self._camera(c, raw, now, mono)
                    shown.append(self._as_shown(c))
            self._missing(seen)
            commands["camlist"] = "ok"
        except ApiError as exc:
            commands["camlist"] = str(exc)
            login_failed = login_failed or is_login_failure(exc)
            unreachable = unreachable and isinstance(exc, Unreachable)
        if all(v != "ok" for v in commands.values()):
            if unreachable and self.web_down_since is None:
                self.web_down_since = now
                out.append(Event(int(now), "api", "web_unreachable", "", {}))
            err = commands.get("camlist") or "no answer"
            self.snapshot = ApiSnapshot(
                ok=False, error=err, commands=commands, login_failed=login_failed
            )
            self.snapshot_ts = now
            raise ApiError(err)
        if self.web_down_since is not None:  # answering again
            down = round(now - self.web_down_since)
            out.append(Event(int(now), "api", "web_back", "", {"down_s": down}))
            self.web_down_since = None
        self.snapshot = self._snapshot(shown, status, commands, now)
        self.snapshot_ts = now
        return out

    def _as_shown(self, c: CameraState) -> CameraState:
        key = f"camera:{c.short_name.lower()}"
        state = self.tracks[key].state
        if state == "healthy":
            self.last_up[key] = c
        if state == "pending":
            return self.last_up.get(key, c)
        return c

    def _check_restart(self, status: dict) -> None:
        """A smaller uptime or another version means Blue Iris restarted: its no-signal
        counters started again, so the next values are a new baseline, not increases."""
        up = _uptime(status.get("uptime"))
        data = getattr(getattr(self.api, "session", None), "data", None) or {}
        version = str(data.get("version") or "") or None
        restarted = (up is not None and self.uptime is not None and up < self.uptime) or (
            version is not None and self.version is not None and version != self.version
        )
        if restarted:
            self.no_signal.clear()
        if up is not None:
            self.uptime = up
        if version is not None:
            self.version = version

    def _missing(self, seen: set[str]) -> None:
        """A camera not in a valid list may be removed or hidden; either way it is not being
        watched. A pending period ends; a reported outage stays open until it is seen
        healthy (or paused or disabled)."""
        for key, t in self.tracks.items():
            if key not in seen and t.state != "down":
                t.state = "unobservable"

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

    def _camera(self, c: CameraState, raw: dict, now: float, mono: float) -> list[Record]:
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
        out += self._transition(key, c, now, mono)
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

    def _transition(self, key: str, c: CameraState, now: float, mono: float) -> list[Record]:
        """Down only after DOWN_AFTER seconds of looks that all showed no signal, with no gap
        longer than MAX_GAP, so a normal reconnect or a gap in polling is not an outage. Up
        only on a look that shows the camera healthy."""
        t = self.tracks.setdefault(key, _Track())
        obs = _observe(c)
        fresh = t.seen_mono is not None and mono - t.seen_mono <= MAX_GAP
        out: list[Record] = []
        if obs == "no_signal":
            if t.state == "pending" and fresh:
                if mono - t.since_mono >= DOWN_AFTER:
                    t.state = "down"
                    out.append(
                        Event(int(t.since_wall), "api", "camera_down", key, {"error": c.error})
                    )
            elif t.state != "down":
                t.state, t.since_wall, t.since_mono = "pending", now, mono
        elif obs == "healthy":
            if t.state == "down":
                data: dict[str, Any] = {"down_s": round(mono - t.since_mono)}
                if not fresh and t.seen_mono is not None:
                    data["unobserved_s"] = round(mono - t.seen_mono)  # it came back in here
                out.append(Event(int(now), "api", "camera_up", key, data))
            t.state = "healthy"
        elif obs in ("paused", "disabled"):
            if t.state == "down":  # stopped by the user: not a recovery
                out.append(
                    Event(int(now), "api", "camera_down_ended", key,
                          {"down_s": round(mono - t.since_mono), "reason": obs})
                )  # fmt: skip
            t.state = obs
        else:  # no flags: nothing to judge by, and not a look at the camera's signal
            if t.state != "down":
                t.state = "unobservable"
            return out
        t.seen_mono = mono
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
            sample(key, "total_mb", "MB", _num(d.get("total")))  # drive size, for the gauge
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
        return {"profile": self.profile, "no_signal": self.no_signal, "uptime": self.uptime,
                "version": self.version}  # fmt: skip

    def restore(self, state: dict[str, Any]) -> None:
        if isinstance(state.get("profile"), int):
            self.profile = state["profile"]
        if isinstance(state.get("no_signal"), dict):
            self.no_signal = {str(k): int(v) for k, v in state["no_signal"].items()}
        if isinstance(state.get("uptime"), int):
            self.uptime = state["uptime"]
        if isinstance(state.get("version"), str):
            self.version = state["version"]
