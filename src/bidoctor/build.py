"""Which build of bi-doctor is installed.

``scripts/build-release.ps1`` writes ``build.json`` into the package just before the
wheel is built: the short commit ID, whether the build included uncommitted changes,
and the build time (UTC). Running from a source checkout there is no such file.
"""

from __future__ import annotations

import json
from functools import cache
from importlib import resources
from typing import Any

from bidoctor import __version__

BUILD_FILE = "build.json"


@cache
def build_info() -> dict[str, Any] | None:
    try:
        text = resources.files("bidoctor").joinpath(BUILD_FILE).read_text(encoding="utf-8")
        data = json.loads(text)
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def describe(info: dict[str, Any] | None = None, *, use_installed: bool = True) -> str:
    """ "0.1.0 (build 6a39730, 2026-11-22)", or "0.1.0 (source)" without a build file."""
    if info is None and use_installed:
        info = build_info()
    if not info or not info.get("commit"):
        return f"{__version__} (source)"
    commit = str(info["commit"]) + ("+changes" if info.get("dirty") else "")
    built = str(info.get("built") or "")[:10]
    return f"{__version__} (build {commit}{', ' + built if built else ''})"
