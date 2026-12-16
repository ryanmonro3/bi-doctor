"""``bidoctor compare``: what moved after a change, from the monitor's store (read only).

Without ``--at``: the changes of the last days (Blue Iris updates, changed settings,
notes) and how much moved after each. With ``--at "2026-12-01 14:00"`` (this PC's time): the
series that moved after that moment, against the same number of days before. The store is
readable only by Administrators, so this runs elevated (the app and the Start menu do).
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime

from bidoctor.core import timefmt

NO_DATA = (
    "The monitor has no data yet. Install it with 'bidoctor monitor install' (or bidoctor "
    "setup), then come back after it has run for a while."
)
NOT_ADMIN = (
    "The monitor's data can only be read as an administrator. Use the Start menu shortcut "
    "(bi-doctor) or an administrator window."
)


def add_parser(sub) -> None:
    p = sub.add_parser(
        "compare", help="what moved after a Blue Iris update, a setting change or a time you pick"
    )
    p.add_argument("--at", help='compare around this time, "YYYY-MM-DD" or "YYYY-MM-DD HH:MM"')
    p.add_argument("--days", type=int, default=30, help="how far back to look for changes (30)")
    p.add_argument("--json", action="store_true", help="print as JSON")
    p.set_defaults(handler=cmd_compare)


def parse_at(text: str) -> datetime:
    for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return datetime.strptime(text.strip(), fmt)
        except ValueError:
            continue
    raise ValueError(f'"{text}" is not a date like 2026-12-01 or 2026-12-01 14:00')


def _open():
    from bidoctor.core.paths import Paths
    from bidoctor.monitor.store import Store, StoreError, StoreTooNew, default_path

    db = default_path(Paths.default())
    if not db.exists():
        print(NO_DATA, file=sys.stderr)
        return None
    try:
        return Store(db, readonly=True)
    except PermissionError:
        print(NOT_ADMIN, file=sys.stderr)
    except (StoreTooNew, StoreError) as exc:
        print(f"The monitor's data could not be read: {exc}", file=sys.stderr)
    return None


def cmd_compare(args: argparse.Namespace) -> int:
    from bidoctor.analysis.changes import MAX_WINDOW_DAYS, changes_report, compare_at, describe
    from bidoctor.analysis.trends import DAY, load_history
    from bidoctor.cli.incident_cmd import _names

    at = None
    if args.at:
        try:
            at = parse_at(args.at)
        except ValueError as exc:
            print(exc, file=sys.stderr)
            return 2
    if not 1 <= args.days <= 365:
        print("--days must be from 1 to 365.", file=sys.stderr)
        return 2
    st = _open()
    if st is None:
        return 1
    names = _names()
    with st:
        latest, first = st.latest_sample_ts(), st.first_hourly_ts()
        if not latest or not first:
            print(NO_DATA, file=sys.stderr)
            return 1
        if at is not None:
            ts = int(at.timestamp())
            h = load_history(st, ts - MAX_WINDOW_DAYS * DAY, latest)
            crashes = [
                e.ts for e in st.events("crash", since=ts - MAX_WINDOW_DAYS * DAY, until=latest + 1)
            ]
            results = [
                dict(compare_at(h, ts, first, latest, crashes), label="the time you gave", kinds=[])
            ]
        else:
            results = changes_report(st, latest - args.days * DAY, latest)
    if args.json:
        print(json.dumps(results, indent=2, default=str))
        return 0
    if not results:
        print(f"No changes in the last {args.days} days (updates, changed settings, notes).")
        return 0
    for r in results:
        when = timefmt.stamp(datetime.fromtimestamp(r["ts"]))
        print(f"\n{when}  {r['label']}")
        if r["window_days"] < 2:
            print("  Too soon to say, or not enough data before it (needs 2 days each side).")
            continue
        worse = sum(1 for x in r["rows"] if x["verdict"] == "worse")
        better = sum(1 for x in r["rows"] if x["verdict"] == "better")
        print(f"  {r['window_days']} days each side: {worse} worse, {better} better, "
              f"{r['same']} about the same; crashes {r['crashes_before']} before, "
              f"{r['crashes_after']} after")  # fmt: skip
        for x in r["rows"][: (len(r["rows"]) if at else 6)]:
            name = names.get(x["subject"]) or x["subject"].split(":", 1)[-1]
            print(f"    [{x['verdict']}] {describe(x, name)}")
    return 0
