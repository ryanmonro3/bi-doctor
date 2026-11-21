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
# Version 1: ``connections`` is keyed by Blue Iris camera short name (older files used
# the display name; lookups accept both). Files without a version are version 0.
CONFIG_VERSION = 1


DEFAULT_PING_SECONDS = 1
PING_SECONDS_RANGE = (1, 60)
DEFAULT_RETENTION_DAYS = 30
RETENTION_DAYS_RANGE = (7, 365)


class ConfigError(Exception):
    pass


def _bounded(value: Any, default: int, low: int, high: int) -> int:
    """An integer setting: missing or unreadable gives the default; out of range is clamped."""
    if value is None or isinstance(value, bool):
        return default
    try:
        n = int(value)
    except (TypeError, ValueError):
        return default
    return max(low, min(high, n))


@dataclass
class Location:
    latitude: float
    longitude: float
    source: str = "user"  # "user" or "blue-iris"


@dataclass
class Config:
    connections: dict[str, str] = field(default_factory=dict)  # camera short name -> wifi/wired
    location: Location | None = None
    scan_ping_seconds: int = 60
    internet_target: str = "1.1.1.1"
    monitor_enabled: bool = False
    # Monitor: seconds between pings to each device (summarised per minute before saving).
    monitor_ping_seconds: int = DEFAULT_PING_SECONDS
    # Monitor: days of per-minute data to keep (hourly summaries are kept for a year).
    retention_days: int = DEFAULT_RETENTION_DAYS
    setup_done: bool = False
    config_version: int = CONFIG_VERSION  # version of the file this was read from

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
            monitor_ping_seconds=_bounded(
                data.get("monitor_ping_seconds"), DEFAULT_PING_SECONDS, *PING_SECONDS_RANGE
            ),
            retention_days=_bounded(
                data.get("retention_days"), DEFAULT_RETENTION_DAYS, *RETENTION_DAYS_RANGE
            ),
            setup_done=bool(data.get("setup_done", False)),
            config_version=int(data.get("config_version", 0)),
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
    except (ValueError, TypeError, KeyError) as exc:
        # Do not fall back to defaults: the next save would overwrite the user's settings.
        raise ConfigError(
            f"{path} could not be read ({type(exc).__name__}: {exc}). Fix the file, or "
            "delete it and run 'bidoctor setup' again."
        ) from None


def save(cfg: Config, paths: Paths | None = None) -> Path:
    """Write atomically so a crash never leaves a half-written config.

    Refuses to overwrite a file written by a newer bi-doctor (after a downgrade), so
    settings this version does not understand are not silently dropped.
    """
    if cfg.config_version > CONFIG_VERSION:
        raise ConfigError(
            f"{config_path(paths)} was written by a newer bi-doctor (config version "
            f"{cfg.config_version}); upgrade bi-doctor before changing settings."
        )
    cfg.config_version = CONFIG_VERSION
    path = config_path(paths)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".config-", suffix=".json")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(cfg.to_dict(), f, indent=2)
    os.replace(tmp, path)
    return path
