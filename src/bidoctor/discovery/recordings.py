"""Recording files in Blue Iris's storage folders: names, sizes and times only.

A directory listing: no file is opened, read or changed. Blue Iris names a recording
``<camera short name>.<YYYYMMDD_HHMMSS>[Z].<ext>`` (seen on 6.1.6:
``Deck.20261210_165437Z.bvr``; with ``Z`` the time is UTC, without it local time). The
name gives the start; the file's last write time is the end. On the test PC the next
file starts about half a second before the previous one ends.

Used by STO-006 (gaps when a recording is cut by size) and DB-003 (files Blue Iris no
longer counts).
"""

from __future__ import annotations

import os
import re
import time
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime

VIDEO = (".bvr", ".mp4", ".mkv", ".avi")
MAX_FILES = 300_000  # per scan; a folder cut short is marked incomplete
KEEP_DAYS = 8  # files kept with their times (older ones are only counted)
_NAME = re.compile(r"^(?P<cam>.+?)\.(?P<ts>\d{8}_\d{6})(?P<z>Z?)\.", re.IGNORECASE)


@dataclass(frozen=True)
class RecFile:
    camera: str  # short name from the file name, as written
    start: float  # UTC seconds, from the name
    end: float  # UTC seconds, last write time
    size: int
    name: str


@dataclass
class FolderListing:
    name: str  # Blue Iris's folder name (New, Stored...)
    path: str
    files: int = 0  # recording files
    bytes: int = 0
    complete: bool = True  # False when the listing failed or stopped at MAX_FILES
    recent: list[RecFile] = field(default_factory=list)


@dataclass
class Recordings:
    folders: list[FolderListing]
    listed_at: float

    def by_camera(self) -> dict[str, list[RecFile]]:
        """Recent files per camera short name (lower case), oldest first; a file seen in
        two folders (moved while listing) once."""
        out: dict[str, dict[str, RecFile]] = {}
        for f in self.folders:
            for r in f.recent:
                out.setdefault(r.camera.lower(), {})[r.name.lower()] = r
        return {k: sorted(v.values(), key=lambda r: r.start) for k, v in out.items()}

    def folder(self, name: str) -> FolderListing | None:
        return next((f for f in self.folders if f.name.lower() == name.lower()), None)


def parse_name(name: str) -> tuple[str, float] | None:
    """(camera, start in UTC seconds) from a recording's file name, or None."""
    m = _NAME.match(name)
    if not m:
        return None
    try:
        when = datetime.strptime(m.group("ts"), "%Y%m%d_%H%M%S")
    except ValueError:
        return None
    start = when.replace(tzinfo=UTC).timestamp() if m.group("z") else when.timestamp()
    return m.group("cam"), start


def _walk(path: str) -> Iterable[os.DirEntry]:
    stack = [path]
    while stack:
        with os.scandir(stack.pop()) as it:
            for e in it:
                if e.is_dir(follow_symlinks=False):
                    stack.append(e.path)
                elif e.is_file(follow_symlinks=False):
                    yield e


def list_folders(storage, now: float | None = None, max_files: int = MAX_FILES) -> Recordings:
    """List the recording files in each storage folder that has an absolute path on this
    PC. A path shared by two folders is listed once."""
    now = time.time() if now is None else now
    keep_after = now - KEEP_DAYS * 86400
    seen_paths: set[str] = set()
    budget = max_files
    out = []
    for f in storage:
        path = f.path
        if not path or not os.path.isabs(path) or not os.path.isdir(path):
            continue
        norm = os.path.normcase(os.path.abspath(path))
        if norm in seen_paths:
            continue
        seen_paths.add(norm)
        listing = FolderListing(f.name, path)
        try:
            for e in _walk(path):
                if not e.name.lower().endswith(VIDEO):
                    continue
                if budget <= 0:
                    listing.complete = False
                    break
                budget -= 1
                try:
                    st = e.stat()
                except OSError:  # deleted by Blue Iris while listing
                    continue
                listing.files += 1
                listing.bytes += st.st_size
                parsed = parse_name(e.name)
                if parsed and st.st_mtime >= keep_after:
                    cam, start = parsed
                    listing.recent.append(RecFile(cam, start, st.st_mtime, st.st_size, e.name))
        except OSError:
            listing.complete = False
        out.append(listing)
    return Recordings(out, now)
