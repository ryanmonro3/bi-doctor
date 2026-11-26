"""Blue Iris settings and Windows facts, as snapshots stored only when they change.

The settings snapshot keeps what a person or Blue Iris itself might change (streams,
decoding, recording and watchdog per profile, web server, storage, AI) and leaves out
values Blue Iris updates all the time (alert positions, counters). Passwords are
already removed when the registry is read; the old remote-AI values are left out.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from bidoctor.discovery import model, registry, sysinfo
from bidoctor.discovery.redact import scrub_url
from bidoctor.discovery.registry import Tree, subtree, value
from bidoctor.monitor.runtime import Collector, Record, Snapshot

CAMERA_KEYS = (
    "enabled", "ip", "ip_port", "ip_port2", "ip_path", "ip_subpath", "mainxres", "mainyres",
    "fullxres", "fullyres", "xres", "yres", "interval", "ip_hwaccel", "smartdecode",
    "overlays", "gpu", "ip_recmb", "ip_rtsptime", "https",
)  # fmt: skip
CLIP_KEYS = ("transcode", "dualstream", "vcodec", "movieformat", "recnosignal")
WATCHDOG_KEYS = ("enabled", "timeout", "retries", "reboot", "rebootx", "reconnect")
OPTION_KEYS = ("hwaccel", "Service", "autoupdate", "LogEnable")


def _pick(t: Tree, keys: tuple[str, ...]) -> dict[str, Any]:
    return {k: value(t, k) for k in keys if value(t, k) is not None}


def _per_profile(t: Tree, keys: tuple[str, ...]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    top = _pick(t, keys)
    if top:
        out["all"] = top
    for name, sub in sorted(t["keys"].items()):
        if name.isdigit() and (vals := _pick(sub, keys)):
            out[name] = vals
    return out


PATH_KEYS = ("ip_path", "ip_subpath")


def _scrub_paths(values: dict[str, Any]) -> dict[str, Any]:
    return {k: scrub_url(v) if k in PATH_KEYS else v for k, v in values.items()}


def scrub_settings(snap: Any) -> Any:
    """A stored settings snapshot with camera paths scrubbed (older versions kept them)."""
    if not isinstance(snap, dict) or not isinstance(snap.get("cameras"), dict):
        return snap
    cams = {
        k: {**c, "values": _scrub_paths(c.get("values") or {})} if isinstance(c, dict) else c
        for k, c in snap["cameras"].items()
    }
    return {**snap, "cameras": cams}


def settings_snapshot(tree: Tree) -> dict[str, Any]:
    bi = model.from_tree(tree)
    cameras = {}
    for name, ct in sorted(subtree(tree, "Cameras")["keys"].items()):
        short = str(value(ct, "shortname") or name)
        cameras[short] = {
            "name": name,
            "values": _scrub_paths(_pick(ct, CAMERA_KEYS)),
            "clips": _per_profile(subtree(ct, "Clips"), CLIP_KEYS),
            "watchdog": _per_profile(subtree(ct, "Watchdog"), WATCHDOG_KEYS),
        }
    web = bi.web
    return {
        "version": bi.version,
        "options": _pick(subtree(tree, "Options"), OPTION_KEYS),
        "web": {
            "enabled": web.enabled,
            "port": web.port,
            "https": web.https_enabled,
            "https_port": web.https_port,
            "authenticate": web.authenticate,
            "autoban": web.autoban,
            "ban_attempts": web.ban_attempts,
        },  # fmt: skip
        "storage": [
            {
                "name": f.name,
                "path": f.path,
                "limit_gb": f.size_limit_gb if f.limit_by_size else None,
                "limit_hours": f.age_limit_hours if f.limit_by_age else None,
            }
            for f in bi.storage
            if f.path
        ],  # fmt: skip
        "db_path": bi.db_path,
        "ai": {k: v for k, v in sorted(bi.ai.items()) if not str(k).startswith("deepstack")},
        "cameras": cameras,
    }


def sysinfo_snapshot(info: dict[str, Any]) -> dict[str, Any]:
    """Windows facts without the parts that change by themselves."""
    out = {k: v for k, v in info.items() if k not in ("system_events", "elevated")}
    if isinstance(out.get("volumes"), list):
        out["volumes"] = [
            {k: v for k, v in d.items() if k != "free_gb"}
            for d in out["volumes"]
            if isinstance(d, dict)
        ]
    pf = out.get("pagefile")
    if isinstance(pf, dict) and isinstance(pf.get("files"), list):
        # A system-managed page file grows and shrinks by itself; its size is not a setting.
        out["pagefile"] = {
            **pf,
            "files": [
                {k: v for k, v in f.items() if k not in ("peak_mb", "allocated_mb")}
                for f in pf["files"]
                if isinstance(f, dict)
            ],
        }
    if isinstance(out.get("os"), dict):
        # The commit limit follows the page file; boots are recorded as events.
        out["os"] = {k: v for k, v in out["os"].items() if k not in VOLATILE_OS}
    gpus = out.get("gpus")
    if isinstance(gpus, dict):
        gpus = [gpus]
    if isinstance(gpus, list):
        # Windows adds this adapter while a Remote Desktop session is connected.
        out["gpus"] = [
            g for g in gpus if not (isinstance(g, dict) and g.get("name") in SESSION_GPUS)
        ]
    return out


VOLATILE_OS = ("last_boot", "commit_limit_gb")
SESSION_GPUS = ("Microsoft Remote Display Adapter",)


class SettingsCollector(Collector):
    name = "settings"
    interval = 900.0

    def __init__(self, read_tree: Callable[[], Tree] = registry.read_windows_registry) -> None:
        self.read_tree = read_tree

    def collect(self, now: float) -> list[Record]:
        return [Snapshot("settings", settings_snapshot(self.read_tree()), now, scrub_settings)]


class SysinfoCollector(Collector):
    name = "sysinfo"
    interval = 3600.0

    def __init__(self, read: Callable[[], dict[str, Any]] = sysinfo.collect) -> None:
        self.read = read

    def collect(self, now: float) -> list[Record]:
        return [Snapshot("sysinfo", sysinfo_snapshot(self.read()), now, sysinfo_snapshot)]
