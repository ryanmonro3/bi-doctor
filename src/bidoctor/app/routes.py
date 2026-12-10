"""What the app's server answers. Each route gets the App and the request's arguments and
returns (HTTP status, JSON value). Everything here reads; nothing changes Blue Iris,
Windows or the cameras."""

from __future__ import annotations

import threading
import time
from typing import Any

from bidoctor import __version__
from bidoctor.core import timefmt

SEVERITIES = ("critical", "high", "medium", "low", "info")
TASK_CHECK_EVERY = 60.0  # schtasks is slow; the page asks every minute
_task_cache: dict[str, Any] = {}


def _task_installed(now: float) -> bool | None:
    if now - _task_cache.get("at", 0.0) >= TASK_CHECK_EVERY:
        from bidoctor.monitor import task

        _task_cache.update(at=now, value=task.is_installed())
    return _task_cache.get("value")


def status(app, args: dict[str, Any]) -> tuple[int, Any]:
    """The header: is the monitor running, how new is its data, what is open."""
    from bidoctor.monitor.runtime import is_alive, read_heartbeat
    from bidoctor.monitor.store import Store, StoreError, default_path

    now = time.time()
    hb = read_heartbeat(app.paths.data)
    if not hb:
        state = "never"
    elif is_alive(hb, now):
        state = "running"
    else:
        state = "stopped"
    out: dict[str, Any] = {
        "version": __version__,
        "clock": timefmt.current(),
        "now": int(now),
        "monitor": {
            "state": state,
            "updated": (hb or {}).get("updated"),
            "stopped": (hb or {}).get("stopped"),
            "task_installed": _task_installed(now),
        },
        "newest_sample": None,
        "findings": {s: 0 for s in SEVERITIES},
        "store_error": None,
    }
    db = default_path(app.paths)
    if db.exists():
        try:
            with Store(db, readonly=True) as st:
                out["newest_sample"] = st.latest_sample_ts()
                for f in st.findings():
                    if f.state == "open" and not f.muted:
                        out["findings"][f.severity] = out["findings"].get(f.severity, 0) + 1
        except (StoreError, OSError) as exc:
            out["store_error"] = str(exc)
    return 200, out


DASHBOARD_KEEP = 60.0  # seconds a built document is reused (several windows, quick reloads)
_dashboard_cache: dict[int, tuple[float, dict[str, Any]]] = {}
_dashboard_lock = threading.Lock()


def dashboard(app, args: dict[str, Any]) -> tuple[int, Any]:
    """The dashboard document (the same as ``bidoctor dashboard`` makes), built from the
    store when asked, read-only. ``days``: the longest range, 8 to 365 (default 30)."""
    from bidoctor.cli.dashboard_cmd import _connections, _names
    from bidoctor.dashboard import data
    from bidoctor.monitor.store import Store, StoreError, StoreTooNew, default_path

    try:
        days = int(args.get("days") or 30)
    except ValueError:
        return 400, {"error": "days must be a whole number"}
    if not data.MIN_DAYS <= days <= data.MAX_DAYS:
        return 400, {"error": f"days must be from {data.MIN_DAYS} to {data.MAX_DAYS}"}
    db = default_path(app.paths)
    if not db.exists():
        return 404, {"error": "The monitor has not recorded anything yet. Install it with "
                     "Run setup, or wait a few minutes after it starts."}  # fmt: skip
    with _dashboard_lock:  # one build at a time: each takes a few seconds
        now = time.monotonic()
        hit = _dashboard_cache.get(days)
        if hit and now - hit[0] < DASHBOARD_KEEP:
            return 200, hit[1]
        try:
            with Store(db, readonly=True) as st:
                doc = data.build(st, names=_names(), connections=_connections(app.paths), days=days)
        except StoreTooNew as exc:
            return 409, {"error": str(exc)}
        except StoreError as exc:
            return 500, {"error": f"The monitor's data could not be read: {exc}"}
        doc["links"] = []  # the app opens reports itself, not as files beside a page
        _dashboard_cache.clear()
        _dashboard_cache[days] = (now, doc)
    return 200, doc


ROUTES = {("GET", "/api/status"): status, ("GET", "/api/dashboard"): dashboard}
