"""What the app's server answers. Each route gets the App and the request's arguments and
returns (HTTP status, JSON value). Everything here reads; nothing changes Blue Iris,
Windows or the cameras."""

from __future__ import annotations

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


ROUTES = {("GET", "/api/status"): status}
