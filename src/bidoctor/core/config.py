"""bi-doctor's own settings, stored as JSON in the config folder.

Nothing here is required: every value has a default, and ``bidoctor setup``
fills in what discovery cannot know (which cameras are on Wi-Fi, the real
location of the PC).
"""

from __future__ import annotations

import json
import os
import re
import tempfile
from dataclasses import asdict, dataclass, field
from datetime import date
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
    except TypeError, ValueError:
        return default
    return max(low, min(high, n))


# A check ID ("NET-001") or a finding key ("NET-001@camera:pool").
# Subject keys can contain spaces ("SEC-003@item:intel amt").
RULE_KEY = re.compile(r"^[A-Z]{2,5}-\d{3}(@\S.*)?$")
_RULE_FIELDS = {"enabled", "muted", "muted_until", "reason", "thresholds"}


@dataclass
class RuleSetting:
    """One entry of the ``rules`` section, for a check ID or a single finding key.

    ``muted`` is None when the entry says nothing about muting, False when it
    explicitly unmutes one finding of a muted check, and True when muted (until
    ``muted_until`` if given, otherwise until unmuted).
    """

    enabled: bool = True
    muted: bool | None = None
    muted_until: date | None = None
    reason: str = ""
    thresholds: dict[str, float] = field(default_factory=dict)
    extra: dict[str, Any] = field(default_factory=dict)  # fields from newer versions

    def is_muted(self, today: date) -> bool:
        return bool(self.muted) and (self.muted_until is None or self.muted_until >= today)

    @classmethod
    def from_dict(cls, key: str, data: Any) -> RuleSetting:
        where = f"rules > {key}"
        if not isinstance(data, dict):
            raise ValueError(f'{where} must be an object, for example {{"enabled": false}}')
        enabled = data.get("enabled", True)
        if not isinstance(enabled, bool):
            raise ValueError(f"{where} > enabled must be true or false")
        until = data.get("muted_until")
        if until is not None:
            try:
                until = date.fromisoformat(str(until))
            except ValueError:
                raise ValueError(f"{where} > muted_until must be a date like 2026-12-31") from None
        muted = data.get("muted", True if until else None)
        if muted is not None and not isinstance(muted, bool):
            raise ValueError(f"{where} > muted must be true or false")
        thresholds = data.get("thresholds") or {}
        if not isinstance(thresholds, dict):
            raise ValueError(f"{where} > thresholds must be an object")
        nums = {}
        for name, v in thresholds.items():
            if isinstance(v, bool) or not isinstance(v, int | float) or v < 0:
                raise ValueError(f"{where} > thresholds > {name} must be a number, 0 or more")
            nums[str(name)] = float(v)
        if "@" in key and (nums or not enabled):
            raise ValueError(
                f"{where}: a single finding can only be muted. Turn off or change "
                f"thresholds for the whole check ({key.split('@')[0]})."
            )
        return cls(
            enabled=enabled,
            muted=muted,
            muted_until=until,
            reason=str(data.get("reason") or ""),
            thresholds=nums,
            extra={k: v for k, v in data.items() if k not in _RULE_FIELDS},
        )

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = dict(self.extra)
        if not self.enabled:
            out["enabled"] = False
        if self.muted is not None:
            out["muted"] = self.muted
        if self.muted_until:
            out["muted_until"] = self.muted_until.isoformat()
        if self.reason:
            out["reason"] = self.reason
        if self.thresholds:
            out["thresholds"] = {k: _plain(v) for k, v in sorted(self.thresholds.items())}
        return out

    def is_default(self) -> bool:
        return not self.to_dict()


def _plain(v: float) -> int | float:
    return int(v) if float(v).is_integer() else v


# Retired checks whose per-subject entries (mutes) move to the check that took them over.
# A bare ID is not moved: muting all of NET-005 (wired cameras) must not mute all of NET-001.
MOVED_RULES = {"NET-005": "NET-001"}


def _moved(key: str) -> str:
    rule_id, sep, subject = key.partition("@")
    if sep and rule_id in MOVED_RULES:
        return f"{MOVED_RULES[rule_id]}@{subject}"
    return key


def _rules_from(data: Any) -> dict[str, RuleSetting]:
    if data is None:
        return {}
    if not isinstance(data, dict):
        raise ValueError("rules must be an object keyed by check ID")
    out = {}
    for key, entry in data.items():
        key = str(key).strip()
        if not RULE_KEY.match(key):
            raise ValueError(
                f"rules > {key!r} is not a check ID (like NET-001) or a finding key "
                "(like NET-001@camera:pool)"
            )
        out[key] = RuleSetting.from_dict(key, entry)
    for key in [k for k in out if _moved(k) != k]:
        new = _moved(key)
        setting = out.pop(key)
        if new not in out:  # an entry already made for the new check wins
            moved = RuleSetting.from_dict(new, setting.to_dict())
            moved.extra["moved_from"] = key.partition("@")[0]
            out[new] = moved
    return out


@dataclass
class Location:
    latitude: float
    longitude: float
    source: str = "user"  # "user", "zip" or "blue-iris"
    zip: str | None = None  # the US ZIP code it was looked up from (source "zip")

    @classmethod
    def from_dict(cls, data: Any, zip_code: Any = None) -> Location | None:
        """A location from config.json, or None if it is missing or damaged. The ZIP
        code is a separate top-level key (``location_zip``): bi-doctor 0.2 reads the
        location as exactly latitude, longitude and source."""
        if not isinstance(data, dict):
            return None
        try:
            lat, lon = float(data["latitude"]), float(data["longitude"])
        except KeyError, TypeError, ValueError:
            return None
        if not (-90 <= lat <= 90 and -180 <= lon <= 180):
            return None
        z = zip_code or data.get("zip")  # "zip" inside: 0.3 pre-release files
        return cls(lat, lon, str(data.get("source") or "user"), str(z) if z else None)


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
    # How times are shown: "24h" (14:05) or "12h" (2:05 PM).
    clock: str = "24h"
    # Per check ID or finding key: turned off, muted, or changed thresholds.
    rules: dict[str, RuleSetting] = field(default_factory=dict)
    config_version: int = CONFIG_VERSION  # version of the file this was read from

    def rule_setting(self, key: str) -> RuleSetting:
        """The entry for ``key``, created if missing (for editing commands)."""
        return self.rules.setdefault(key, RuleSetting())

    def prune_rules(self) -> None:
        """Drop entries that no longer change anything."""
        self.rules = {k: v for k, v in self.rules.items() if not v.is_default()}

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
            location=Location.from_dict(loc, data.get("location_zip")),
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
            clock=str(data.get("clock")) if data.get("clock") in ("24h", "12h") else "24h",
            rules=_rules_from(data.get("rules")),
            config_version=int(data.get("config_version", 0)),
        )

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        if d["location"]:
            z = d["location"].pop("zip")
            if z:
                d["location_zip"] = z  # outside "location": 0.2 can still read it
        d["rules"] = {k: v.to_dict() for k, v in sorted(self.rules.items()) if not v.is_default()}
        return d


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
