"""Builds the monitor's collectors from this PC's Blue Iris setup and config.json."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field

from bidoctor.core import config as config_mod
from bidoctor.core.paths import Paths
from bidoctor.monitor.collectors.network import Device, PingCollector, PortCollector
from bidoctor.monitor.runtime import Collector


@dataclass
class MonitorPlan:
    collectors: list[Collector]
    notes: list[str] = field(default_factory=list)
    retention_days: int = 30


def devices_from(bi, info: dict, internet: str) -> list[Device]:
    """The scan's network-test targets, with the stable subject keys the store uses."""
    from bidoctor.core.scan import _targets

    keys = {c.name: f"camera:{c.short_name.lower()}" for c in bi.cameras}
    keys |= {"Router": "device:router", "Internet": "device:internet"}
    return [
        Device(keys.get(t.name, f"item:{t.name.lower()}"), t.address, t.port, t.fallback_port)
        for t in _targets(bi, info, internet)
    ]


def probe_names(bi) -> dict[str, str]:
    """Subject key -> the name the scan gives that device's network result."""
    names = {f"camera:{c.short_name.lower()}": c.name for c in bi.cameras}
    return names | {"device:router": "Router", "device:internet": "Internet"}


def folder_limits(bi) -> dict[str, dict[str, float | None]]:
    """Blue Iris's limits per storage folder, keyed like the store (folder:new)."""
    return {
        f"folder:{f.name.lower()}": {
            "size_limit_gb": f.size_limit_gb if f.limit_by_size else None,
            "age_limit_hours": f.age_limit_hours if f.limit_by_age else None,
        }
        for f in bi.storage
        if f.name
    }


def build(
    paths: Paths | None = None, *, say: Callable[[str], None] = lambda _m: None
) -> MonitorPlan:
    from bidoctor.api.client import BlueIrisApi
    from bidoctor.core import secrets
    from bidoctor.discovery import model, registry, sysinfo
    from bidoctor.monitor.collectors.api import ApiCollector
    from bidoctor.monitor.collectors.bilog import BilogCollector
    from bidoctor.monitor.collectors.crashpages import CrashPagesCollector
    from bidoctor.monitor.collectors.dailyreport import DailyReportCollector
    from bidoctor.monitor.collectors.findings import FindingsCollector
    from bidoctor.monitor.collectors.perf import PerfCollector
    from bidoctor.monitor.collectors.settings import SettingsCollector, SysinfoCollector
    from bidoctor.monitor.collectors.winevents import WinEventsCollector

    paths = paths or Paths.default()
    cfg = config_mod.load(paths)
    notes: list[str] = []
    say("Reading Blue Iris settings")
    bi = model.from_tree(registry.read_windows_registry(), connections=cfg.connections)
    say("Reading Windows settings")
    try:
        info = sysinfo.collect()
    except Exception as exc:  # noqa: BLE001 - the monitor still runs without it
        info = {}
        notes.append(f"Windows information unavailable at start: {exc}")
    devices = devices_from(bi, info, cfg.internet_target)
    collectors: list[Collector] = [
        PingCollector(devices, cfg.monitor_ping_seconds),
        PortCollector(devices),
    ]
    api_collector = None
    try:
        creds = secrets.load(paths)
    except secrets.SecretError as exc:
        creds = None
        notes.append(str(exc))
    if creds is None:
        notes.append(
            "No Blue Iris user saved: live camera data is not collected (bidoctor set-credentials)."
        )
    elif not bi.web.enabled or not bi.web.port:
        notes.append("The Blue Iris web server is off: live camera data is not collected.")
    else:
        api_collector = ApiCollector(BlueIrisApi.local(bi.web.port, creds, paths))
        collectors.append(api_collector)
    names = {c.short_name: c.short_name for c in bi.cameras} | {
        c.name: c.short_name for c in bi.cameras
    }
    collectors.append(BilogCollector(bi.log_path_pattern, names))
    collectors.append(WinEventsCollector())
    service = (
        (info.get("service") or {}).get("name") if isinstance(info.get("service"), dict) else None
    )
    try:
        from bidoctor.monitor.winperf import WindowsPerf

        perf = WindowsPerf()
        if perf.gpu_error:
            notes.append(f"GPU use is not collected: {perf.gpu_error}.")
        collectors.append(PerfCollector(perf, service or "BlueIris"))
    except OSError as exc:
        notes.append(f"Process and GPU use are not collected: {exc}")
    collectors.append(SettingsCollector())
    collectors.append(SysinfoCollector())
    collectors.append(FindingsCollector(paths, devices, probe_names(bi), api_collector))
    collectors.append(CrashPagesCollector(paths, probe_names(bi)))
    collectors.append(DailyReportCollector(paths, probe_names(bi), folder_limits(bi)))
    return MonitorPlan(collectors, notes, cfg.retention_days)
