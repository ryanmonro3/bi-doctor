"""What the checks could actually see: inputs per check, and each camera's live state.

A check whose input is missing (no Blue Iris log, no live camera list, no network
results...) did not look, so finding nothing proves nothing. The monitor holds such
findings open instead of resolving them, and reports say what was not observed.
"""

from __future__ import annotations

from typing import Any

from bidoctor.rules.engine import Context
from bidoctor.rules.helpers import recent_items
from bidoctor.rules.storage import bi_folder_used_mb

# Inputs each check needs. A check with any input missing is "not evaluated".
#   logs        the Blue Iris log files
#   camera_log  camera lines in a format bi-doctor recognises
#   ai_log      AI activity in the log (the built-in AI is in use)
#   history     the Windows crash and event history
#   sysinfo     the Windows settings (PowerShell script)
#   probes      network results (the scan's test, or the monitor's pings)
#   api_attempt a live API result, even a failed one
#   api         a successful Blue Iris login
#   api_cameras a valid camera list from Blue Iris
#   monitor_api the monitor's data from Blue Iris's web API (needs a saved Blue Iris user)
#   trend_data  at least 10 days of the monitor's hourly history (the TRD- checks)
#   trend_run   at least 3 days of it (TRD-001: the current Blue Iris run)
#   monitor_ai  the monitor has AI check times from the Blue Iris log (TRD-005)
#   recordings  a listing of the recording folders
#   storage_used Blue Iris's own "used" figure per folder (live status, or the monitor)
RULE_INPUTS: dict[str, tuple[str, ...]] = {
    "AI-001": ("logs", "camera_log", "ai_log"), "AI-002": ("logs", "ai_log"),
    "CAM-003": ("logs", "camera_log"), "DB-001": ("logs",), "DB-002": ("logs",),
    "AI-003": ("logs",), "AI-004": ("logs",), "LOG-001": ("logs",),
    "NET-001": ("logs", "camera_log"), "NET-007": ("logs", "camera_log"),
    "SEC-004": ("logs",), "SEC-006": ("logs",), "SEC-007": ("logs",),
    "STB-001": ("history",), "STB-002": ("history",), "STB-003": ("history",),
    "STB-004": ("history", "sysinfo"), "STB-005": ("sysinfo",), "STB-006": ("history", "sysinfo"),
    "STB-007": ("logs", "camera_log", "history"),
    "SEC-002": ("sysinfo",), "SEC-003": ("sysinfo",), "STO-002": ("sysinfo",),
    "STO-003": ("sysinfo",), "SYS-001": ("sysinfo",), "SYS-002": ("sysinfo",),
    "SYS-003": ("sysinfo",), "SYS-005": ("sysinfo",), "SYS-006": ("sysinfo",),
    "API-005": ("monitor_api",), "STO-005": ("monitor_api",), "SYS-007": ("monitor",),
    "STO-006": ("recordings",), "DB-003": ("recordings", "storage_used"),
    "TRD-001": ("trend_run",), "TRD-002": ("trend_data",), "TRD-003": ("trend_data",),
    "TRD-004": ("trend_data", "monitor_api"), "TRD-005": ("trend_data", "monitor_ai"),
    "TRD-006": ("trend_data",),
    "TRD-007": ("monitor",), "TRD-008": ("monitor",),
    "NET-003": ("ping_data",), "NET-004": ("probes",),
    "API-001": ("api_cameras",), "API-002": ("api_cameras",), "API-003": ("api",),
    "API-004": ("api_attempt",),
}  # fmt: skip

INPUT_REASON = {
    "logs": "the Blue Iris log could not be read",
    "camera_log": "the camera lines in the Blue Iris log are in a format bi-doctor does not "
    "recognise, so finding no stream losses in them proves nothing",
    "ai_log": "the Blue Iris log shows no AI activity in the last 30 days: AI is off, or "
    "Blue Iris uses a separate AI server, which bi-doctor watches only for not responding "
    "(AI-004)",
    "history": "the Windows event history could not be read",
    "sysinfo": "the Windows settings could not be read",
    "probes": "there are no network results",
    "ping_data": "there are no network results and no ping history from the monitor",
    "monitor": "the monitor is not installed, or has not recorded anything yet",
    "monitor_api": "the monitor has no data from Blue Iris's web API in the last day (no "
    "saved Blue Iris user, or the monitor is not installed)",
    "trend_data": "the monitor has less than 10 days of history yet",
    "trend_run": "the monitor has less than 3 days of history yet",
    "monitor_ai": "the monitor has no AI check times from the Blue Iris log in the last "
    "day (AI is off, or the monitor cannot read the log)",
    "recordings": "the recording folders could not be listed",
    "storage_used": "there is no storage figure from Blue Iris (no saved user, and no monitor)",
    "api_attempt": "there is no live data from Blue Iris (no saved user, or no recent poll)",
    "api": "bi-doctor could not log in to Blue Iris",
    "api_cameras": "Blue Iris did not return a valid camera list",
}


def _has_history(ctx: Context) -> bool:
    try:
        return ctx.store is not None and bool(ctx.store.latest_sample_ts())
    except Exception:  # noqa: BLE001 - a store that cannot be read has no history
        return False


TREND_DAYS = 10


def _has_days(ctx: Context, days: int) -> bool:
    """At least ``days`` between the oldest hourly summary and the newest sample."""
    try:
        if ctx.store is None:
            return False
        first, latest = ctx.store.first_hourly_ts(), ctx.store.latest_sample_ts()
        return bool(first and latest) and latest - first >= days * 86400
    except Exception:  # noqa: BLE001 - a store that cannot be read has no history
        return False


def _has_ai_times(ctx: Context) -> bool:
    try:
        latest = ctx.store.latest_sample_ts() if ctx.store is not None else None
        return bool(latest) and ctx.store.has_metric_since("bilog", "ai_ms", latest - 86400)
    except Exception:  # noqa: BLE001 - a store that cannot be read has no history
        return False


def _has_api_history(ctx: Context) -> bool:
    """An api sample within a day of the store's newest sample."""
    try:
        latest = ctx.store.latest_sample_ts() if ctx.store is not None else None
        return bool(latest) and ctx.store.has_source_since("api", latest - 86400)
    except Exception:  # noqa: BLE001 - a store that cannot be read has no history
        return False


def missing_inputs(ctx: Context) -> dict[str, str]:
    """Input -> why it is missing, for every input that is not available."""
    snap = ctx.api
    have = {
        "logs": ctx.logs is not None,
        "camera_log": ctx.logs is None or camera_log_recognised(ctx),
        "ai_log": ctx.logs is None or ai_activity(ctx),
        "history": ctx.history is not None,
        "sysinfo": bool(ctx.sysinfo),
        "probes": bool(ctx.probes),
        "ping_data": bool(ctx.probes) or _has_history(ctx),
        "monitor": _has_history(ctx),
        "monitor_api": _has_api_history(ctx),
        "trend_data": _has_days(ctx, TREND_DAYS),
        "trend_run": _has_days(ctx, 3),
        "monitor_ai": _has_ai_times(ctx),
        "recordings": bool(ctx.recordings and any(f.complete for f in ctx.recordings.folders)),
        "storage_used": bool(bi_folder_used_mb(ctx)),
        "api_attempt": snap is not None,
        "api": bool(snap is not None and snap.ok),
        "api_cameras": bool(snap is not None and snap.ok and snap.cameras_ok),
    }
    reasons = {name: INPUT_REASON[name] for name, ok in have.items() if not ok}
    if snap is not None and not snap.ok and snap.error:
        # The live checks say why: the web server did not answer, or the login (with the
        # next try's time after refusals).
        why = f"bi-doctor could not use the Blue Iris web API: {snap.error}"
        for name in ("api", "api_cameras"):
            if name in reasons:
                reasons[name] = why
    return reasons


# The format test needs enough camera lines to judge, and almost none recognised.
MIN_CAMERA_LINES = 200
MIN_KNOWN_SHARE = 0.05


def camera_log_recognised(ctx: Context) -> bool:
    """False when the log has plenty of lines from this Blue Iris's cameras but almost
    none start like a camera line bi-doctor knows (another version's or language's
    wording). Without the camera list, or with few lines, it cannot tell: True."""
    if not ctx.logs or not ctx.bi or not ctx.bi.cameras:
        return True
    cams = [o for o in ctx.logs.lines_by_object if ctx.camera_for_log_name(o)]
    total = sum(ctx.logs.lines_by_object[o] for o in cams)
    known = sum(ctx.logs.known_by_object.get(o, 0) for o in cams)
    return total < MIN_CAMERA_LINES or known >= MIN_KNOWN_SHARE * total


def ai_activity(ctx: Context) -> bool:
    """Any AI check or AI error in the last 30 days of the log. bi-doctor reads only the
    built-in AI's lines, so none at all means the AI checks had nothing to look at."""
    if not ctx.logs:
        return False
    if recent_items(ctx, ctx.logs.ai_errors):
        return True
    return any(recent_items(ctx, checks) for checks in ctx.logs.ai_checks.values())


def unevaluated(ctx: Context) -> dict[str, str]:
    """Check ID -> why it could not be evaluated."""
    missing = missing_inputs(ctx)
    out = {}
    for rule_id, inputs in RULE_INPUTS.items():
        for i in inputs:
            if i in missing:
                out[rule_id] = missing[i]
                break
    return out


def camera_states(ctx: Context) -> list[dict[str, Any]]:
    """Each Blue Iris camera's live state as bi-doctor observed it:
    healthy, no_signal, paused, disabled or unobservable (with the reason)."""
    if not ctx.bi:
        return []
    snap = ctx.api
    cams_ok = bool(snap is not None and snap.ok and snap.cameras_ok)
    out = []
    for cam in ctx.bi.cameras:
        key = f"camera:{cam.short_name.lower()}"
        state, reason = "unobservable", None
        live = snap.camera(cam.short_name) if cams_ok else None
        if not cam.enabled:
            state = "disabled"
        elif snap is None:
            reason = "no live data from Blue Iris"
        elif not cams_ok:
            reason = (
                snap.error if not snap.ok else snap.commands.get("camlist")
            ) or "no camera list"
        elif live is None:
            # Not proof that it was removed: the user's camera groups may hide it.
            reason = "not in Blue Iris's camera list for this user"
        elif live.paused:
            state = "paused"
        elif live.no_signal is True or live.online is False:
            state = "no_signal"
        elif live.no_signal is None and live.online is None:
            reason = "Blue Iris did not say whether it has a signal"
        else:
            state = "healthy"
        out.append({"name": cam.name, "key": key, "state": state, "reason": reason})
    return out


def held_keys(ctx: Context) -> dict[str, str]:
    """Finding keys that cannot be confirmed or cleared now (camera not observable)."""
    out = {}
    for c in camera_states(ctx):
        if c["state"] == "unobservable":
            for rule_id in ("API-001", "API-002"):
                out[f"{rule_id}@{c['key']}"] = c["reason"] or "camera not observed"
    return out


def coverage(ctx: Context) -> dict[str, Any]:
    """For findings.json: what could be checked, and each camera's live state."""
    snap = ctx.api
    if snap is None:
        api = {"status": "not used"}
    elif not snap.ok:
        api = {"status": "unavailable", "error": snap.error}
    else:
        bad = {k: v for k, v in snap.commands.items() if v != "ok"}
        api = {"status": "partial" if bad else "ok", "commands": dict(snap.commands)}
        if snap.observed:
            api["observed"] = dict(snap.observed)
    return {
        "inputs_missing": missing_inputs(ctx),
        "not_evaluated": unevaluated(ctx),
        "api": api,
        "cameras": camera_states(ctx),
    }
