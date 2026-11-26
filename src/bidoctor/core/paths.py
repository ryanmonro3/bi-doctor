"""Locations of bi-doctor's configuration, data, reports and secrets.

By default everything lives under %ProgramData%\\bi-doctor, which the installer
restricts to SYSTEM and Administrators. Set BIDOCTOR_HOME to use another folder
(tests, development, or a portable setup).
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

APP_NAME = "bi-doctor"
SUBDIRS = ("config", "data", "reports", "secret")


def default_root() -> Path:
    override = os.environ.get("BIDOCTOR_HOME")
    if override:
        return Path(override)
    program_data = os.environ.get("PROGRAMDATA") or r"C:\ProgramData"
    return Path(program_data) / APP_NAME


@dataclass(frozen=True)
class Paths:
    root: Path

    @classmethod
    def default(cls) -> Paths:
        return cls(default_root())

    @staticmethod
    def default_root_ignoring_env() -> Path:
        program_data = os.environ.get("PROGRAMDATA") or r"C:\ProgramData"
        return Path(program_data) / APP_NAME

    @property
    def config(self) -> Path:
        return self.root / "config"

    @property
    def data(self) -> Path:
        return self.root / "data"

    @property
    def reports(self) -> Path:
        return self.root / "reports"

    @property
    def secret(self) -> Path:
        return self.root / "secret"

    def subdirs(self) -> dict[str, Path]:
        return {name: self.root / name for name in SUBDIRS}

    def ensure(self) -> None:
        """Create the folders if they are missing (does not change permissions)."""
        for path in self.subdirs().values():
            path.mkdir(parents=True, exist_ok=True)
