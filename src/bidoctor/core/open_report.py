"""Find and open the latest report.

Reports live in an Administrators-only folder, which a normal (non-elevated)
browser cannot read. So the report is copied to the current user's local
application data folder and opened from there through Explorer, which starts
the browser without administrator rights.
"""

from __future__ import annotations

import os
import secrets
import shutil
import subprocess
import sys
from html import escape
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


def view_base() -> Path:
    return Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "bi-doctor" / "view"


REDIRECT_NAME = "open-bi-doctor.html"


def view_redirect(url: str) -> Path:
    """A page in the user's view folder that goes straight to ``url``, for opening an
    address from an elevated program: Explorer opens a file in the user's own browser,
    but given a web address by an elevated program it opens a folder instead."""
    base = view_base()
    for p in (base.parent, base, base / REDIRECT_NAME):
        if p.is_symlink() or p.is_junction():
            raise OSError(f"{p} is a link; remove it and try again")
    base.mkdir(parents=True, exist_ok=True)
    u = escape(url, quote=True)
    page = (
        "<!doctype html><html lang='en'><head><meta charset='utf-8'>"
        f"<meta http-equiv='refresh' content='0;url={u}'>"
        "<meta name='referrer' content='no-referrer'><title>bi-doctor</title></head>"
        f"<body><p>Opening bi-doctor... <a href='{u}'>Open it</a></p></body></html>"
    )
    # A new file under a random name (never through anything already there), then moved
    # into place.
    tmp = base / f".{secrets.token_hex(8)}.tmp"
    with open(tmp, "x", encoding="utf-8") as f:
        f.write(page)
    target = base / REDIRECT_NAME
    os.replace(tmp, target)
    return target


def remove_view_redirect() -> None:
    base = view_base()
    target = base / REDIRECT_NAME
    if any(p.is_symlink() or p.is_junction() for p in (base.parent, base, target)):
        return  # never delete through a link
    if target.is_file():
        target.unlink(missing_ok=True)


def view_copy(report: Path) -> Path:
    base = view_base()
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
