"""Find and open the latest report.

Reports live in an Administrators-only folder, which a normal (non-elevated)
browser cannot read. So the report is copied to the current user's local
application data folder and opened from there through Explorer, which starts
the browser without administrator rights.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

from bidoctor.core import winpaths
from bidoctor.core.paths import Paths

ENTRY_FILES = ("index.html", "findings.html")


def latest_report(paths: Paths | None = None) -> Path | None:
    root = (paths or Paths.default()).reports
    if not root.is_dir():
        return None
    candidates = []
    for folder in root.iterdir():
        if not folder.is_dir():
            continue
        for name in ENTRY_FILES:
            f = folder / name
            if f.is_file():
                candidates.append((f.stat().st_mtime, f))
                break
    return max(candidates)[1] if candidates else None


def view_copy(report: Path) -> Path:
    base = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "bi-doctor" / "view"
    dest = base / report.parent.name
    # This runs elevated: never copy through a link someone placed in the user's profile.
    for p in (base.parent, base, dest):
        if p.is_symlink() or p.is_junction():
            raise OSError(f"{p} is a link; remove it and try again")
    if dest.exists():
        shutil.rmtree(dest)
    shutil.copytree(report.parent, dest)
    return dest / report.name


def open_latest(paths: Paths | None = None) -> Path | None:
    report = latest_report(paths)
    if report is None:
        return None
    target = view_copy(report)
    if sys.platform == "win32":
        subprocess.Popen([winpaths.explorer(), str(target)])  # noqa: S603
    return target
