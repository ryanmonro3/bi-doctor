"""``bidoctor dashboard``: make the dashboard page from the monitor's store and open it.

The store is readable only by Administrators, so this runs elevated (the Start menu
shortcut does). The page is written to ``reports\\dashboard\\<time>\\`` with its data as
``dashboard.json``, and copied to the user's own view folder for the browser, as the
other reports are. Daily reports and crash pages from the period are copied next to it,
so its links work in the copy too.
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

from bidoctor.core import timefmt

KEEP = 10  # dashboards kept; older ones are removed when a new one is made
NO_DATA = (
    "The monitor has no data yet. Install it with 'bidoctor monitor install' (or Run setup), "
    "then come back after it has run for a while."
)
NOT_ADMIN = (
    "The monitor's data can only be read as an administrator. Use the Start menu shortcut "
    "(bi-doctor > Open dashboard) or an administrator window."
)


def add_parser(sub) -> None:
    p = sub.add_parser(
        "dashboard", help="graphs over time from the monitor's data, in your browser"
    )
    p.add_argument(
        "--days", type=int, default=30, help="length of the longest view, 8-365 (default 30)"
    )
    p.add_argument("--no-open", action="store_true", help="make the page but do not open it")
    p.set_defaults(handler=cmd_dashboard)


def cmd_dashboard(args: argparse.Namespace) -> int:
    from bidoctor.core.paths import Paths
    from bidoctor.dashboard import data
    from bidoctor.monitor.store import Store, StoreError, StoreTooNew, default_path

    if not data.MIN_DAYS <= args.days <= data.MAX_DAYS:
        print(f"--days must be from {data.MIN_DAYS} to {data.MAX_DAYS}.", file=sys.stderr)
        return 2
    paths = Paths.default()
    db = default_path(paths)
    if not db.exists():
        print(NO_DATA, file=sys.stderr)
        return 1
    try:
        st = Store(db, readonly=True)
    except PermissionError:
        print(NOT_ADMIN, file=sys.stderr)
        return 1
    except StoreTooNew as exc:
        print(f"{exc}", file=sys.stderr)
        return 1
    except StoreError as exc:
        print(f"The monitor's data could not be read: {exc}", file=sys.stderr)
        return 1
    with st:
        doc = data.build(st, names=_names(), connections=_connections(paths), days=args.days)
    page = write(doc, paths.reports)
    ranges = doc["ranges"]
    longest = ranges[list(ranges)[-1]]
    print(f"Dashboard: {page}")
    print(f"  {len(longest['series'])} series, {len(doc['events'])} events, "
          f"up to {_local(doc['newest_sample'])}")  # fmt: skip
    if not args.no_open and sys.platform == "win32":
        import subprocess

        from bidoctor.core import winpaths
        from bidoctor.core.open_report import view_copy

        subprocess.Popen([winpaths.explorer(), str(view_copy(page))])  # noqa: S603
    return 0


def write(doc: dict[str, Any], reports: Path, now: datetime | None = None) -> Path:
    """Write the page, its data and copies of the period's reports; keep the last KEEP."""
    from bidoctor.dashboard import page

    root = reports / "dashboard"
    folder = root / (now or datetime.now()).strftime("%Y%m%d-%H%M%S")
    folder.mkdir(parents=True, exist_ok=True)
    doc = dict(doc, links=_copy_reports(doc, reports, folder))
    (folder / "dashboard.json").write_text(
        json.dumps(doc, separators=(",", ":"), allow_nan=False), "utf-8"
    )
    target = folder / "dashboard.html"
    target.write_text(page.render(doc), "utf-8")
    _prune(root)
    return target


def _copy_reports(doc: dict[str, Any], reports: Path, folder: Path) -> list[dict[str, Any]]:
    """Copies of the daily reports and crash pages in the longest range, in a ``reports``
    folder next to the page, and the links to them (relative, so they work in the copy)."""
    ranges = doc["ranges"]
    start = ranges[list(ranges)[-1]]["from"]
    out: list[dict[str, Any]] = []
    dest = folder / "reports"
    for kind, sub, name, fmt, label in (
        ("daily", "daily", "daily.html", "%Y-%m-%d", "Daily report {0:%a %d %b %Y}"),
        ("crash", "crashes", "crash.html", "%Y%m%d-%H%M%S", "Crash {0:%d %b %Y} {1}"),
    ):
        base = reports / sub
        if not base.is_dir():
            continue
        for d in sorted(base.iterdir()):
            src = d / name
            try:
                when = datetime.strptime(d.name, fmt)
            except ValueError:
                continue
            if not src.is_file() or d.is_symlink() or when.timestamp() < start:
                continue
            copy = dest / f"{kind}-{d.name}.html"
            copy.parent.mkdir(exist_ok=True)
            shutil.copyfile(src, copy)
            text = label.format(when, timefmt.clock(when))
            out.append({"ts": int(when.timestamp()), "kind": kind, "label": text,
                        "href": f"reports/{copy.name}"})  # fmt: skip
    return sorted(out, key=lambda x: x["ts"])


def _prune(root: Path) -> None:
    old = sorted(d for d in root.iterdir() if d.is_dir() and not d.is_symlink())[:-KEEP]
    for d in old:
        shutil.rmtree(d, ignore_errors=True)


def _names() -> dict[str, str]:
    from bidoctor.cli.incident_cmd import _names as names

    return names()


def _connections(paths) -> dict[str, str]:
    """Camera tags from bidoctor setup, keyed like the series (camera:<short name>)."""
    from bidoctor.core import config

    try:
        cfg = config.load(paths)
    except Exception:  # noqa: BLE001 - tags are a nicety on the page
        return {}
    return {f"camera:{k.lower()}": v for k, v in cfg.connections.items()}


def _local(ts: int | None) -> str:
    return timefmt.stamp(datetime.fromtimestamp(ts)) if ts else "-"
