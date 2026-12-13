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
MAX_FILES = 300_000  # per folder; a folder cut short is marked incomplete
MAX_SECONDS = 120.0  # for the whole listing (a slow network share); the rest is incomplete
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
    complete: bool = True  # False when the listing failed or stopped (MAX_FILES, MAX_SECONDS)
    recent: list[RecFile] = field(default_factory=list)


@dataclass
class Recordings:
    folders: list[FolderListing]
    listed_at: float

    def by_camera(self, complete_only: bool = False) -> dict[str, list[RecFile]]:
        """Recent files per camera short name (lower case), oldest first; a file seen in
        two folders (moved while listing) once. ``complete_only``: leave out folders whose
        listing stopped early (a missing file would look like a gap)."""
        out: dict[str, dict[str, RecFile]] = {}
        for f in self.folders:
            if complete_only and not f.complete:
                continue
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


def _norm(path: str) -> str:
    return os.path.normcase(os.path.abspath(path))


def _walk(path: str, skip: set[str]) -> Iterable[os.DirEntry]:
    """Files under ``path``, not going into the folders in ``skip`` (other storage
    folders inside this one, listed on their own)."""
    stack = [path]
    while stack:
        with os.scandir(stack.pop()) as it:
            for e in it:
                if e.is_dir(follow_symlinks=False):
                    if _norm(e.path) not in skip:
                        stack.append(e.path)
                elif e.is_file(follow_symlinks=False):
                    yield e


def list_folders(
    storage,
    now: float | None = None,
    max_files: int = MAX_FILES,
    max_seconds: float = MAX_SECONDS,
    clock=time.monotonic,
) -> Recordings:
    """List the recording files in each storage folder that has an absolute path on this
    PC. A path shared by two folders is listed once; a folder inside another one is
    listed only as itself."""
    now = time.time() if now is None else now
    keep_after = now - KEEP_DAYS * 86400
    paths = [f.path for f in storage if f.path and os.path.isabs(f.path)]
    roots = {_norm(p) for p in paths}
    seen_paths: set[str] = set()
    deadline = clock() + max_seconds
    out = []
    for f in storage:
        path = f.path
        if not path or not os.path.isabs(path) or not os.path.isdir(path):
            continue
        norm = _norm(path)
        if norm in seen_paths:
            continue
        seen_paths.add(norm)
        listing = FolderListing(f.name, path)
        budget = max_files
        try:
            for e in _walk(path, roots - {norm}):
                if not e.name.lower().endswith(VIDEO):
                    continue
                if budget <= 0 or clock() > deadline:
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
