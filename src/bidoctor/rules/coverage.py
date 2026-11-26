"""What the checks could actually see: inputs per check, and each camera's live state.

A check whose input is missing (no Blue Iris log, no live camera list, no network
results...) did not look, so finding nothing proves nothing. The monitor holds such
findings open instead of resolving them, and reports say what was not observed.
"""

from __future__ import annotations

from typing import Any

from bidoctor.rules.engine import Context

# Inputs each check needs. A check with any input missing is "not evaluated".
#   logs        the Blue Iris log files
#   history     the Windows crash and event history
#   sysinfo     the Windows settings (PowerShell script)
#   probes      network results (the scan's test, or the monitor's pings)
#   api_attempt a live API result, even a failed one
#   api         a successful Blue Iris login
#   api_cameras a valid camera list from Blue Iris
RULE_INPUTS: dict[str, tuple[str, ...]] = {
    "AI-001": ("logs",), "AI-002": ("logs",), "CAM-003": ("logs",), "DB-001": ("logs",),
    "LOG-001": ("logs",), "NET-001": ("logs",), "NET-002": ("logs",), "NET-005": ("logs",),
    "NET-006": ("logs",), "SEC-004": ("logs",), "SEC-006": ("logs",),
    "STB-001": ("history",), "STB-002": ("history",), "STB-003": ("history",),
    "STB-004": ("history", "sysinfo"), "STB-005": ("sysinfo",), "STB-006": ("history", "sysinfo"),
    "STB-007": ("logs", "history"),
    "SEC-002": ("sysinfo",), "SEC-003": ("sysinfo",), "STO-002": ("sysinfo",),
    "STO-003": ("sysinfo",), "SYS-001": ("sysinfo",), "SYS-002": ("sysinfo",),
    "SYS-003": ("sysinfo",),
    "NET-003": ("probes",), "NET-004": ("probes",),
    "API-001": ("api_cameras",), "API-002": ("api_cameras",), "API-003": ("api",),
    "API-004": ("api_attempt",),
}  # fmt: skip

INPUT_REASON = {
    "logs": "the Blue Iris log could not be read",
    "history": "the Windows event history could not be read",
    "sysinfo": "the Windows settings could not be read",
    "probes": "there are no network results",
    "api_attempt": "there is no live data from Blue Iris (no saved user, or no recent poll)",
    "api": "bi-doctor could not log in to Blue Iris",
    "api_cameras": "Blue Iris did not return a valid camera list",
}


def missing_inputs(ctx: Context) -> dict[str, str]:
    """Input -> why it is missing, for every input that is not available."""
    snap = ctx.api
    have = {
        "logs": ctx.logs is not None,
        "history": ctx.history is not None,
        "sysinfo": bool(ctx.sysinfo),
        "probes": bool(ctx.probes),
        "api_attempt": snap is not None,
        "api": bool(snap is not None and snap.ok),
        "api_cameras": bool(snap is not None and snap.ok and snap.cameras_ok),
    }
    return {name: INPUT_REASON[name] for name, ok in have.items() if not ok}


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
