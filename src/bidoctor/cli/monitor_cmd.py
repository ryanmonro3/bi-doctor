"""``bidoctor monitor run|status|install|uninstall``."""

from __future__ import annotations

import argparse
import json
import signal
import sys
import time
from datetime import datetime
from pathlib import Path

LOG_NAME = "monitor.log"
LOG_MAX = 1 << 20  # bytes before monitor.log is rotated to monitor.log.1


def _file_log(data_dir: Path):
    path = data_dir / LOG_NAME

    def log(message: str) -> None:
        try:
            if path.exists() and path.stat().st_size > LOG_MAX:
                path.replace(path.with_suffix(".log.1"))
            with path.open("a", encoding="utf-8") as f:
                f.write(f"{datetime.now():%Y-%m-%d %H:%M:%S} {message.rstrip()}\n")
        except OSError:
            pass

    return log


def _ago(ts, now) -> str:
    if not ts:
        return "never"
    s = max(0, int(now - float(ts)))
    return f"{s} s ago" if s < 120 else f"{s // 60} min ago" if s < 7200 else f"{s // 3600} h ago"


def cmd_run(args: argparse.Namespace) -> int:
    from bidoctor.core.paths import Paths
    from bidoctor.monitor.runtime import Monitor, MonitorAlreadyRunning
    from bidoctor.monitor.setup import build

    paths = Paths.default()
    paths.data.mkdir(parents=True, exist_ok=True)
    log = _file_log(paths.data)
    plan = build(paths, say=lambda m: print(f"... {m}", flush=True))
    for n in plan.notes:
        print(f"Note: {n}")
        log(f"note: {n}")
    monitor = Monitor(paths.data, plan.collectors, retention_days=plan.retention_days, log=log)
    monitor.notes.extend(plan.notes)
    seconds = args.minutes * 60 if args.minutes else None
    names = ", ".join(c.name for c in plan.collectors)
    print(f"Monitoring with: {names}")
    print(
        f"Running for {args.minutes} minutes."
        if args.minutes
        else "Running until stopped (Ctrl+C)."
    )
    log(f"started ({names})")
    previous = signal.signal(signal.SIGINT, lambda *_: monitor.stop())
    try:
        monitor.run(seconds)
    except MonitorAlreadyRunning as exc:
        print(exc, file=sys.stderr)
        return 1
    finally:
        signal.signal(signal.SIGINT, previous)
        log("stopped")
    print("Stopped. 'bidoctor monitor status' shows what was collected.")
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    from bidoctor.core.paths import Paths
    from bidoctor.monitor.runtime import is_alive, read_heartbeat
    from bidoctor.monitor.store import Store, StoreError, default_path

    paths = Paths.default()
    hb = read_heartbeat(paths.data)
    now = time.time()
    info = None
    try:
        with Store(default_path(paths), readonly=True) as st:
            info = st.info()
    except StoreError as exc:
        info = {"error": str(exc)}
    if args.json:
        print(
            json.dumps(
                {"alive": is_alive(hb, now), "heartbeat": hb, "store": info}, indent=2, default=str
            )
        )
        return 0
    if not hb:
        print("The monitor has not run yet on this PC.")
        return 1
    alive = is_alive(hb, now)
    if alive:
        state = "running"
    elif hb.get("stopped"):
        state = f"stopped {_ago(hb.get('stopped'), now)}"
    else:
        state = "not running"
    print(
        f"Monitor: {state}"
        + ("" if hb.get("stopped") else f" (last update {_ago(hb.get('updated'), now)})")
    )
    started = hb.get("started")
    if started:
        when = datetime.fromtimestamp(float(started))
        print(f"  Started {when:%Y-%m-%d %H:%M}, process {hb.get('pid')}")
    print("\nCollectors:")
    for name, st in (hb.get("collectors") or {}).items():
        last_ok = _ago(st.get("last_ok"), now)
        line = (
            f"  {name:<10} last ok {last_ok:<12} runs {st.get('runs', 0):<6} "
            f"records {st.get('records', 0)}"
        )
        if st.get("failures_in_a_row"):
            line += f"  FAILING ({st['failures_in_a_row']}x): {st.get('last_error')}"
        print(line)
    if info and "error" not in info:
        rows = info["rows"]
        print(
            f"\nStore: {info['bytes'] / 1e6:.1f} MB, {rows['samples']:,} minute rows, "
            f"{rows['events']:,} events, {rows['series']} series"
        )
    elif info:
        print(f"\nStore: {info['error']}")
    for w in hb.get("warnings") or []:
        print(f"Warning: {w}")
    return 0 if alive else 1


def cmd_later(args: argparse.Namespace) -> int:
    print(
        f"'bidoctor monitor {args.monitor_action}' is not available yet: the scheduled task "
        "comes in the next step of 0.2. Use 'bidoctor monitor run' for now."
    )
    return 2


def add_parser(sub) -> None:
    p = sub.add_parser("monitor", help="run the continuous monitor, or see what it collected")
    msub = p.add_subparsers(dest="monitor_action", metavar="<action>", required=True)
    a = msub.add_parser("run", help="run the monitor in this window (for testing)")
    a.add_argument("--minutes", type=int, help="stop after this many minutes")
    a.set_defaults(handler=cmd_run)
    a = msub.add_parser("status", help="is the monitor running, and what has it collected")
    a.add_argument("--json", action="store_true", help="print as JSON")
    a.set_defaults(handler=cmd_status)
    for name, text in (("install", "install the scheduled task"), ("uninstall", "remove it")):
        a = msub.add_parser(name, help=f"{text} (coming next)")
        a.set_defaults(handler=cmd_later)
