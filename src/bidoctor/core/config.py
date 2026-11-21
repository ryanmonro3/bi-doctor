"""bi-doctor's own settings, stored as JSON in the config folder.

Nothing here is required: every value has a default, and ``bidoctor setup``
fills in what discovery cannot know (which cameras are on Wi-Fi, the real
location of the PC).
"""

from __future__ import annotations

import json
import os
import tempfile
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from bidoctor.core.paths import Paths

CONFIG_NAME = "config.json"
CONNECTIONS = ("wifi", "wired")


@dataclass
class Location:
    latitude: float
    longitude: float
    source: str = "user"  # "user" or "blue-iris"


@dataclass
class Config:
    connections: dict[str, str] = field(default_factory=dict)  # camera name -> wifi/wired
    location: Location | None = None
    scan_ping_seconds: int = 60
    internet_target: str = "1.1.1.1"
    monitor_enabled: bool = False
    retention_days: int = 90
    setup_done: bool = False

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Config:
        loc = data.get("location")
        conns = {
            str(k): str(v)
            for k, v in (data.get("connections") or {}).items()
            if str(v) in CONNECTIONS
        }
        return cls(
            connections=conns,
            location=Location(**loc) if isinstance(loc, dict) else None,
            scan_ping_seconds=int(data.get("scan_ping_seconds", 60)),
            internet_target=str(data.get("internet_target", "1.1.1.1")),
            monitor_enabled=bool(data.get("monitor_enabled", False)),
            retention_days=int(data.get("retention_days", 90)),
            setup_done=bool(data.get("setup_done", False)),
        )

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def config_path(paths: Paths | None = None) -> Path:
    return (paths or Paths.default()).config / CONFIG_NAME


def load(paths: Paths | None = None) -> Config:
    path = config_path(paths)
    if not path.is_file():
        return Config()
    try:
        return Config.from_dict(json.loads(path.read_text(encoding="utf-8")))
    except (ValueError, TypeError, KeyError):
        return Config()


def save(cfg: Config, paths: Paths | None = None) -> Path:
    """Write atomically so a crash never leaves a half-written config."""
    path = config_path(paths)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".config-", suffix=".json")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(cfg.to_dict(), f, indent=2)
    os.replace(tmp, path)
    return path
