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
