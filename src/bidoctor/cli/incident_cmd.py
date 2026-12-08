"""``bidoctor note`` and ``bidoctor report crash``."""

from __future__ import annotations

import argparse
import sys
import time
from datetime import datetime

from bidoctor.core import timefmt, winpaths


def cmd_note(args: argparse.Namespace) -> int:
    from bidoctor.core.paths import Paths
    from bidoctor.monitor.store import Store, StoreError, default_path

    text = " ".join(args.text).strip()
    if not text:
        print("A note goes on the monitor's timeline, for example 'moved the Wi-Fi access point'.")
        try:
            text = input("Note: ").strip()
        except EOFError:
            text = ""
    if not text:
        print("Nothing saved.")
        return 1
    if len(text) > 1000:
        print("A note can be at most 1000 characters.", file=sys.stderr)
        return 1
    now = int(time.time())
    if args.time:
        try:
            now = _parse_time(args.time)
        except ValueError as exc:
            print(exc, file=sys.stderr)
            return 2
        if now > time.time() + 60:
            print("A note cannot be in the future.", file=sys.stderr)
            return 2
    try:
        with Store(default_path(Paths.default())) as st:
            st.add_note(text, now)
    except StoreError as exc:
        print(exc, file=sys.stderr)
        return 1
    print(f"Note saved at {timefmt.stamp(datetime.fromtimestamp(now))}.")
    return 0


def _parse_time(text: str) -> int:
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%dT%H:%M"):
        try:
            return int(datetime.strptime(text.strip(), fmt).timestamp())
        except ValueError:
            continue
    raise ValueError(f"'{text}' is not a time like 2026-11-22 17:41")


def _names() -> dict[str, str]:
    """Camera display names from Blue Iris, if it is installed here."""
    try:
        from bidoctor.discovery import model, registry
        from bidoctor.monitor.setup import probe_names

        return probe_names(model.from_tree(registry.read_windows_registry()))
    except Exception:  # noqa: BLE001 - names are a nicety; keys are shown instead
        return {}


def cmd_report_crash(args: argparse.Namespace) -> int:
    from bidoctor.core.open_report import view_copy
    from bidoctor.core.paths import Paths
    from bidoctor.monitor import incidents
    from bidoctor.monitor.store import DAY, Store, StoreError, default_path

    paths = Paths.default()
    try:
        st = Store(default_path(paths), readonly=True)
    except StoreError as exc:
        print(exc, file=sys.stderr)
        return 1
    with st:
        if args.time:
            try:
                at = _parse_time(args.time)
            except ValueError as exc:
                print(exc, file=sys.stderr)
                return 2
            crashes = st.events("crash", at - 3600, at + 3601)
            if not crashes:
                print(f"No Blue Iris crash recorded within an hour of {args.time}.")
                return 1
            crash = min(crashes, key=lambda c: abs(c.ts - at))
        else:
            crashes = incidents.unplanned_crashes(st, 0, int(time.time()) + DAY)
            if not crashes:
                print("The monitor has not recorded a Blue Iris crash yet.")
                return 1
            crash = crashes[-1]
        page = incidents.write_crash(incidents.build_crash(st, crash, _names()), paths.reports)
    print(f"Crash at {timefmt.stamp(datetime.fromtimestamp(crash.ts), seconds=True)}: {page}")
    if not args.no_open and sys.platform == "win32":
        import subprocess

        target = view_copy(page)
        subprocess.Popen([winpaths.explorer(), str(target)])  # noqa: S603
    return 0


def cmd_report_daily(args: argparse.Namespace) -> int:
    from datetime import date, timedelta

    from bidoctor.core.open_report import view_copy
    from bidoctor.core.paths import Paths
    from bidoctor.monitor import daily
    from bidoctor.monitor.store import Store, StoreError, default_path

    if args.date in (None, "yesterday"):
        day = date.today() - timedelta(days=1)
    elif args.date == "today":
        day = date.today()
    else:
        try:
            day = date.fromisoformat(args.date)
        except ValueError:
            print(f"'{args.date}' is not a date like 2026-11-22.", file=sys.stderr)
            return 2
    paths = Paths.default()
    try:
        st = Store(default_path(paths), readonly=True)
    except StoreError as exc:
        print(exc, file=sys.stderr)
        return 1
    with st:
        if not daily.has_data(st, day):
            print(f"The monitor recorded nothing on {day.isoformat()}.")
            return 1
        data = daily.build_daily(st, day, _names(), _folder_limits())
    page = daily.write_daily(data, paths.reports)
    print(f"Daily report for {day.isoformat()}: {page}")
    for line in daily.headline(data):
        print(f"  {line}")
    if not args.no_open and sys.platform == "win32":
        import subprocess

        subprocess.Popen([winpaths.explorer(), str(view_copy(page))])  # noqa: S603
    return 0


def _folder_limits() -> dict:
    try:
        from bidoctor.discovery import model, registry
        from bidoctor.monitor.setup import folder_limits

        return folder_limits(model.from_tree(registry.read_windows_registry()))
    except Exception:  # noqa: BLE001 - limits are optional on the page
        return {}


def add_parsers(sub) -> None:
    p = sub.add_parser("note", help="add a timestamped note to the monitor's timeline")
    p.add_argument("text", nargs="*", help="the note (asked for if left out)")
    p.add_argument("--time", help="when it happened, if not now (2026-11-22 21:03)")
    p.set_defaults(handler=cmd_note)
    p = sub.add_parser("report", help="build a report from the monitor's data")
    rsub = p.add_subparsers(dest="report_kind", metavar="<kind>", required=True)
    a = rsub.add_parser("crash", help="a page for one Blue Iris crash (the latest by default)")
    when = a.add_mutually_exclusive_group()
    when.add_argument("--latest", action="store_true", help="the latest crash (default)")
    when.add_argument("--time", help="the crash nearest this local time (2026-11-22 17:41)")
    a.add_argument("--no-open", action="store_true", help="do not open it in the browser")
    a.set_defaults(handler=cmd_report_crash)
    a = rsub.add_parser("daily", help="one day of the monitor's data (yesterday by default)")
    a.add_argument("--date", help="YYYY-MM-DD, 'yesterday' or 'today' (so far)")
    a.add_argument("--no-open", action="store_true", help="do not open it in the browser")
    a.set_defaults(handler=cmd_report_daily)
