"""Discover a Blue Iris installation: settings, cameras, storage and log files."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from bidoctor.discovery import bilog, model, registry, winver


@dataclass
class Discovery:
    bi: model.BlueIris
    log_files: list[Path]
    log_stats: bilog.LogStats | None

    def to_dict(self) -> dict[str, Any]:
        stats = None
        if self.log_stats:
            s = self.log_stats
            stats = {
                "files": s.files,
                "lines": s.lines,
                "parsed": s.parsed,
                "unparsed": s.errors,
                "first": s.first.isoformat() if s.first else None,
                "last": s.last.isoformat() if s.last else None,
                "formats": s.formats,
            }
        return {
            "blue_iris": self.bi.to_dict(),
            "log_files": [str(p) for p in self.log_files],
            "log": stats,
        }


def discover(
    tree: registry.Tree | None = None,
    *,
    scan_logs: bool = True,
    connections: dict[str, str] | None = None,
    log_dir: Path | None = None,
) -> Discovery:
    """Read Blue Iris settings (from the registry unless ``tree`` is given)."""
    from_registry = tree is None
    if tree is None:
        tree = registry.read_windows_registry()
    bi = model.from_tree(tree, connections=connections)
    if from_registry and bi.exe_path:
        version = winver.file_version(bi.exe_path)
        if version:
            bi = model.from_tree(
                tree, exe_version=version, exe_path=bi.exe_path, connections=connections
            )

    pattern = bi.log_path_pattern
    if log_dir is not None:
        name = Path(pattern).name if pattern else "*.txt"
        pattern = str(log_dir / name)
    files = bilog.log_files(pattern)
    stats = None
    if scan_logs and files:
        stats = bilog.LogStats()
        for _ in bilog.read_logs(files, stats):
            pass
    return Discovery(bi, files, stats)


@dataclass
class SystemReport:
    history: Any  # bidoctor.discovery.events.History
    sysinfo: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        h = self.history
        return {
            "crashes": [
                {
                    "time": c.time.isoformat(),
                    "version": c.app_version,
                    "signature": c.signature,
                    "uptime_minutes": round(c.uptime.total_seconds() / 60) if c.uptime else None,
                    "planned": c.planned,
                }
                for c in h.crashes
            ],
            "crash_signatures": dict(h.by_signature().most_common()),
            "service_restarts": [t.isoformat() for t in h.service_restarts],
            "shutdowns": [
                {"time": s.time.isoformat(), "kind": s.kind, "detail": s.detail}
                for s in h.shutdowns
            ],
            "low_memory_events": [t.isoformat() for t in h.low_memory],
            "events_from": h.first_event.isoformat() if h.first_event else None,
            "events_to": h.last_event.isoformat() if h.last_event else None,
            "system": self.sysinfo,
        }


def gather_system(events_xml: Path | None = None, sysinfo_json: Path | None = None) -> SystemReport:
    """Crash/event history and Windows facts (from files when given, else this PC)."""
    from bidoctor.discovery import events, sysinfo

    history = events.load_history(events_xml)
    info = sysinfo.load(sysinfo_json) if sysinfo_json else sysinfo.collect()
    return SystemReport(history, info)
