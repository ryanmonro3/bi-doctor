"""``bidoctor monitor run|status|install|uninstall``."""

from __future__ import annotations

import argparse
import json
import os
import signal
import sys
import time
import traceback
from dataclasses import asdict
from datetime import datetime
from pathlib import Path

from bidoctor.core import timefmt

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


def _below_normal_priority() -> None:
    """The task sets this already; set it again in case the task was edited."""
    try:
        import ctypes

        k32 = ctypes.windll.kernel32
        k32.GetCurrentProcess.restype = ctypes.c_void_p
        k32.SetPriorityClass.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        k32.SetPriorityClass(k32.GetCurrentProcess(), 0x4000)  # BELOW_NORMAL_PRIORITY_CLASS
    except AttributeError, OSError:
        pass


def cmd_run(args: argparse.Namespace) -> int:
    if args.run_home:  # the scheduled task's own --home (the global one is set in main)
        os.environ["BIDOCTOR_HOME"] = args.run_home
    from bidoctor.core.paths import Paths

    paths = Paths.default()
    paths.data.mkdir(parents=True, exist_ok=True)
    log = _file_log(paths.data)
    if not args.task:
        return _run(args, paths, log)
    # Started by the scheduled task: nobody sees the output, so everything goes to the log.
    from bidoctor.monitor.runtime import lock_held

    if lock_held(paths.data):
        return 0  # already running; the 5-minute trigger found it alive
    _below_normal_priority()
    try:
        return _run(args, paths, log)
    except Exception:  # noqa: BLE001 - recorded, and the task tries again in 5 minutes
        log("failed:\n" + traceback.format_exc())
        return 1


def _run(args: argparse.Namespace, paths, log) -> int:
    from bidoctor.monitor.runtime import Monitor, MonitorAlreadyRunning
    from bidoctor.monitor.setup import build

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
        return 0 if args.task else 1
    finally:
        signal.signal(signal.SIGINT, previous)
        log("stopped")
    print("Stopped. 'bidoctor monitor status' shows what was collected.")
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    from bidoctor.analysis.usage import usage_counts
    from bidoctor.core.paths import Paths
    from bidoctor.monitor import task
    from bidoctor.monitor.runtime import is_alive, read_heartbeat
    from bidoctor.monitor.store import Store, StoreError, default_path

    paths = Paths.default()
    hb = read_heartbeat(paths.data)
    now = time.time()
    info = None
    tracked = []
    usage = []
    try:
        with Store(default_path(paths), readonly=True) as st:
            info = st.info()
            tracked = st.findings()
            usage = usage_counts(st, int(now), known=_known_checks())
    except StoreError as exc:
        info = {"error": str(exc)}
    if args.json:
        out = {
            "alive": is_alive(hb, now),
            "task_installed": task.is_installed(),
            "heartbeat": hb,
            "store": info,
            "findings": [asdict(f) for f in tracked],
            "usage": usage,
        }
        print(json.dumps(out, indent=2, default=str))
        return 0
    installed = task.is_installed()
    if installed is not None:
        print(
            "Scheduled task: installed (starts with Windows, checked every "
            f"{task.REPEAT_MINUTES} minutes)"
            if installed
            else "Scheduled task: not installed ('bidoctor monitor install' adds it)"
        )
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
        print(f"  Started {timefmt.stamp(when)}, process {hb.get('pid')}")
    if hb.get("account"):
        print(f"  Account {hb['account']}")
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
    _print_findings(tracked, now)
    _print_usage(usage)
    for w in hb.get("warnings") or []:
        print(f"Warning: {w}")
    return 0 if alive else 1


def _known_checks() -> set[str]:
    from bidoctor.rules.engine import iter_rules

    return {r.rule_id for r in iter_rules()}


def _print_usage(usage: list[dict]) -> None:
    from bidoctor.analysis.usage import usage_line

    if usage:
        print("\nChecks that opened most in the last 30 days:")
        for r in usage[:8]:
            print(f"  {usage_line(r)}")


SEVERITY_ORDER = ("critical", "high", "medium", "low", "info")


def _print_findings(tracked, now: float) -> None:
    open_ = [f for f in tracked if f.state == "open"]
    if not tracked:
        return
    open_.sort(
        key=lambda f: (
            f.muted,
            SEVERITY_ORDER.index(f.severity) if f.severity in SEVERITY_ORDER else 9,
            f.first_seen,
        )
    )
    muted = sum(1 for f in open_ if f.muted)
    extra = f", {muted} muted" if muted else ""
    print(f"\nOpen findings ({len(open_)}{extra}):")
    for f in open_:
        subject = f" ({f.subject})" if f.subject else ""
        first = datetime.fromtimestamp(f.first_seen)
        flag = " [muted]" if f.muted else ""
        if f.held:
            flag += f" [not checked: {f.held}]"
        print(
            f"  [{f.severity.upper():<6}] {f.title}{subject}{flag}\n"
            f"           first seen {timefmt.stamp(first)}, last seen {_ago(f.last_seen, now)}"
        )
    week = now - 7 * 86400
    resolved = [f for f in tracked if f.state == "resolved" and (f.resolved_at or 0) >= week]
    if resolved:
        print(f"Resolved in the last 7 days: {len(resolved)}")
        for f in resolved:
            subject = f" ({f.subject})" if f.subject else ""
            print(f"  {f.title}{subject}, resolved {_ago(f.resolved_at, now)}")


def offer_install(paths, ask, say, *, assume_yes: bool = False) -> bool:
    """Explain the task, ask (default no), install. True if it was installed."""
    from bidoctor.core import config as config_mod
    from bidoctor.monitor import task

    for line in task.consent_text(paths, config_mod.load(paths).retention_days):
        say(line)
    if not assume_yes:
        answer = ask("Install the monitor? [y/N]: ").strip().lower()
        if answer not in ("y", "yes"):
            say("The monitor was not installed. 'bidoctor monitor install' adds it later.")
            return False
    started = time.time()
    task.install(paths)
    say("Scheduled task installed and started.")
    from bidoctor.monitor.runtime import read_heartbeat

    deadline = started + 30
    while time.time() < deadline:
        hb = read_heartbeat(paths.data) or {}
        if float(hb.get("started") or 0) >= started - 1:
            say(f"The monitor is running as {hb.get('account') or 'SYSTEM'}.")
            return True
        time.sleep(1)
    say("The monitor has not reported yet; check 'bidoctor monitor status' in a minute.")
    return True


def cmd_install(args: argparse.Namespace) -> int:
    from bidoctor.core.paths import Paths
    from bidoctor.discovery import registry
    from bidoctor.monitor import task

    if not task.is_admin():
        print("Administrator rights are needed: use 'Run as administrator'.", file=sys.stderr)
        return 1
    try:
        registry.read_windows_registry()
    except registry.RegistryNotFound as exc:
        print(f"Blue Iris was not found on this PC ({exc}).", file=sys.stderr)
        return 1
    paths = Paths.default()
    if args.refresh:
        # Upgrades: the user agreed when the task was first installed. Re-create it with this
        # version's settings (only if it exists) and start it.
        if not task.is_installed():
            print("The monitor's scheduled task is not installed; nothing to update.")
            return 0
        try:
            task.install(paths)
        except task.TaskError as exc:
            print(exc, file=sys.stderr)
            return 1
        print("Monitor task updated and started.")
        return 0
    try:
        return 0 if offer_install(paths, input, print, assume_yes=args.yes) else 1
    except task.TaskError as exc:
        print(exc, file=sys.stderr)
        return 1


def cmd_uninstall(args: argparse.Namespace) -> int:
    from bidoctor.core.paths import Paths
    from bidoctor.monitor import task

    if not task.is_admin():
        print("Administrator rights are needed: use 'Run as administrator'.", file=sys.stderr)
        return 1
    paths = Paths.default()
    try:
        removed = task.uninstall(paths)
    except task.TaskError as exc:
        print(exc, file=sys.stderr)
        return 1
    print(
        "The monitor was stopped and its scheduled task removed."
        if removed
        else "The monitor's scheduled task is not installed."
    )
    print(f"Its data is kept in {paths.data}.")
    return 0


def add_parser(sub) -> None:
    p = sub.add_parser("monitor", help="run the continuous monitor, or see what it collected")
    msub = p.add_subparsers(dest="monitor_action", metavar="<action>", required=True)
    a = msub.add_parser("run", help="run the monitor in this window (for testing)")
    a.add_argument("--minutes", type=int, help="stop after this many minutes")
    a.add_argument("--task", action="store_true", help=argparse.SUPPRESS)
    a.add_argument("--home", dest="run_home", help=argparse.SUPPRESS)
    a.set_defaults(handler=cmd_run)
    a = msub.add_parser("status", help="is the monitor running, and what has it collected")
    a.add_argument("--json", action="store_true", help="print as JSON")
    a.set_defaults(handler=cmd_status)
    a = msub.add_parser("install", help="run the monitor in the background (scheduled task)")
    a.add_argument("--yes", action="store_true", help="do not ask for confirmation")
    a.add_argument("--refresh", action="store_true", help=argparse.SUPPRESS)  # upgrades
    a.set_defaults(handler=cmd_install)
    a = msub.add_parser("uninstall", help="stop the monitor and remove its scheduled task")
    a.set_defaults(handler=cmd_uninstall)
