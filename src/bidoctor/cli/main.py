"""Command-line entry point.

Every command is a thin wrapper around a function in bidoctor.core (or another
library module), so a future UI can call the same functions without
duplicating logic.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import sys
from collections.abc import Callable, Sequence
from pathlib import Path

from bidoctor import __version__
from bidoctor.core import selftest

Handler = Callable[[argparse.Namespace], int]

# Commands that exist in the plan but are not implemented yet: name -> (help, version).
PLANNED = {
    "note": ("add a timestamped note to the monitoring timeline", "0.2"),
    "monitor": ("install, run or check the continuous monitor", "0.2"),
}


def _cmd_selftest(args: argparse.Namespace) -> int:
    checks = selftest.run_selftest()
    result = selftest.overall(checks)
    if args.json:
        print(json.dumps({"result": result, "checks": [c.to_dict() for c in checks]}, indent=2))
    else:
        marks = {selftest.OK: "OK  ", selftest.WARN: "WARN", selftest.FAIL: "FAIL"}
        width = max(len(c.name) for c in checks)
        for c in checks:
            print(f"[{marks[c.status]}] {c.name.ljust(width)}  {c.detail}")
        print(f"\nResult: {result.upper()}")
    return 1 if result == selftest.FAIL else 0


MARK = {"high": "HIGH  ", "medium": "MEDIUM", "low": "LOW   ", "info": "INFO  "}


def _cmd_scan(args: argparse.Namespace) -> int:
    from datetime import timedelta, timezone

    from bidoctor.core.scan import ScanInputs, run_scan
    from bidoctor.discovery.registry import RegistryNotFound, load_tree

    inputs = ScanInputs(
        tree=load_tree(args.registry) if args.registry else None,
        log_files=sorted(args.log_dir.glob("*.txt")) if args.log_dir else None,
        events_xml=args.events,
        sysinfo_json=args.sysinfo,
        ping_seconds=0 if args.no_network else args.seconds,
        tz=timezone(timedelta(minutes=args.tz_offset)) if args.tz_offset is not None else None,
    )
    quiet = args.json
    try:
        result = run_scan(
            inputs,
            out_dir=args.out,
            progress=None if quiet else lambda m: print(f"... {m}", flush=True),
        )
    except RegistryNotFound as exc:
        print(f"Blue Iris was not found on this PC: {exc}", file=sys.stderr)
        return 1
    except PermissionError as exc:
        print(f"Permission denied ({exc}). Run bidoctor as administrator.", file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps(result.to_dict(), indent=2, default=str))
        return 0
    c = result.counts()
    print(
        f"\nFound {len(result.findings)} issues: {c['high']} high, {c['medium']} medium, "
        f"{c['low']} low, {c['info']} info."
    )
    for f in result.findings:
        subject = f" ({f.subject})" if f.subject else ""
        print(f"  [{MARK[f.severity.label]}] {f.title}{subject}")
    for n in result.notes:
        print(f"Note: {n}")
    for e in result.errors:
        print(f"Rule {e.rule_id} failed: {e.error}")
    if result.report_dir:
        print(f"\nFull report: {result.report_dir / 'findings.html'}")
        print("Open it with 'bidoctor open' or the Start menu shortcut 'Open latest report'.")
    return 0


def _cmd_setup(args: argparse.Namespace) -> int:
    from bidoctor.core.setup_wizard import run_setup
    from bidoctor.discovery.registry import RegistryNotFound, load_tree

    try:
        run_setup(tree=load_tree(args.registry) if args.registry else None)
    except RegistryNotFound as exc:
        print(f"Blue Iris was not found on this PC: {exc}", file=sys.stderr)
        return 1
    except PermissionError as exc:
        print(f"Permission denied ({exc}). Run bidoctor as administrator.", file=sys.stderr)
        return 1
    return 0


def _cmd_open(args: argparse.Namespace) -> int:
    from bidoctor.core.open_report import open_latest

    target = open_latest()
    if target is None:
        print("No report yet. Run 'bidoctor scan' first.")
        return 1
    print(f"Opened {target}")
    return 0


def _cmd_rules(args: argparse.Namespace) -> int:
    from bidoctor.rules.engine import iter_rules

    for r in iter_rules():
        print(f"{r.rule_id}  {r.category:<13} {r.title}")
    return 0


def _cmd_discover(args: argparse.Namespace) -> int:
    from bidoctor.core.discover import discover
    from bidoctor.discovery.registry import RegistryNotFound, load_tree

    if args.system:
        from bidoctor.core.discover import gather_system

        rep = gather_system(args.events, args.sysinfo)
        if args.json:
            print(json.dumps(rep.to_dict(), indent=2, default=str))
        else:
            print(format_system(rep))
        return 0
    try:
        tree = load_tree(args.registry) if args.registry else None
        d = discover(tree, scan_logs=not args.no_logs, log_dir=args.log_dir)
    except RegistryNotFound as exc:
        print(f"Blue Iris was not found: {exc}", file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps(d.to_dict(), indent=2, default=str))
        return 0
    print(format_discovery(d))
    return 0


def format_system(rep) -> str:
    from collections import Counter

    h = rep.history
    unplanned = h.unplanned()
    lines = ["Blue Iris crashes (Windows Application log)"]
    if h.first_event:
        lines.append(f"  Events cover {h.first_event:%Y-%m-%d} to {h.last_event:%Y-%m-%d} (UTC)")
    lines.append(
        f"  {len(unplanned)} crashes, {len(h.crashes) - len(unplanned)} during a Windows shutdown"
    )
    for sig, n in h.by_signature().most_common(5):
        lines.append(f"    {n:5d}  {sig}")
    if unplanned:
        per_day = Counter(c.time.date() for c in unplanned)
        recent = sorted(per_day.items())[-14:]
        lines.append("  Crashes per day (last 14 days with crashes):")
        lines.append("    " + "  ".join(f"{d:%m-%d}:{n}" for d, n in recent))
        ups = sorted(c.uptime.total_seconds() / 60 for c in unplanned if c.uptime)
        if ups:
            lines.append(
                f"  Blue Iris had been running {ups[0]:.0f} to {ups[-1]:.0f} minutes "
                f"(median {ups[len(ups) // 2]:.0f}) when it crashed"
            )
    lines.append(f"  Service restarts by Windows: {len(h.service_restarts)}")
    unexpected = [s for s in h.shutdowns if s.kind == "unexpected"]
    lines.append(f"  Unexpected Windows shutdowns: {len(unexpected)}")
    lines.append(f"  Low virtual memory warnings: {len(h.low_memory)}")
    s = rep.sysinfo or {}
    os_ = s.get("os") or {}
    if os_ and "error" not in os_:
        lines += [
            "",
            f"Windows {os_.get('caption', '')} build {os_.get('build', '')}, "
            f"{os_.get('ram_gb')} GB RAM",
        ]
    for g in s.get("gpus") or []:
        lines.append(f"  GPU: {g.get('name')} driver {g.get('driver')}")
    pf = s.get("pagefile") or {}
    if pf and "error" not in pf:
        sizes = ", ".join(f"{f.get('allocated_mb')} MB" for f in pf.get("files", []))
        lines.append(f"  Page file: {'automatic' if pf.get('automatic') else 'fixed'} {sizes}")
    for v in s.get("volumes") or []:
        lines.append(f"  Drive {v.get('drive')} {v.get('free_gb')} of {v.get('size_gb')} GB free")
    return "\n".join(lines)


def format_discovery(d) -> str:
    bi = d.bi
    lines = [
        f"Blue Iris {bi.version or 'unknown version'}"
        + (" (service)" if bi.runs_as_service else ""),
        f"  Program:   {bi.exe_path or '-'}",
        f"  Web server: {'on' if bi.web.enabled else 'off'}, port {bi.web.port}, "
        f"HTTPS {'on' if bi.web.https_enabled else 'off'}",
        f"  Location:  {bi.location.latitude}, {bi.location.longitude}",
        f"  Log files: {len(d.log_files)}",
    ]
    if d.log_stats:
        s = d.log_stats
        lines.append(
            f"             {s.parsed} lines read, {s.errors} unreadable, "
            f"{s.first:%Y-%m-%d} to {s.last:%Y-%m-%d}"
            if s.first and s.last
            else f"             {s.parsed} lines read, {s.errors} unreadable"
        )
    lines.append("")
    lines.append(f"Cameras ({len(bi.cameras)}):")
    header = ("Name", "Enabled", "IP", "Main", "Sub", "Main path", "Sub path", "FPS", "Link")
    rows = [header]
    for c in bi.cameras:
        rows.append(
            (
                c.name,
                "yes" if c.enabled else "no",
                c.ip or "-",
                str(c.main_resolution or "-"),
                str(c.sub_resolution or "-"),
                c.main_path or "-",
                c.sub_path or "-",
                f"{c.expected_fps:g}" if c.expected_fps else "-",
                c.connection or "?",
            )
        )
    widths = [min(max(len(r[i]) for r in rows), 40) for i in range(len(header))]
    for r in rows:
        lines.append("  " + "  ".join(v[:40].ljust(w) for v, w in zip(r, widths, strict=True)))
    lines.append("")
    lines.append("Storage folders:")
    for f in bi.storage:
        if not f.path:
            continue
        limits = []
        if f.limit_by_size and f.size_limit_gb:
            limits.append(f"{f.size_limit_gb:g} GB")
        if f.limit_by_age and f.age_limit_hours:
            limits.append(f"{f.age_limit_hours / 24:g} days")
        lines.append(f"  {f.name:<10} {f.path:<30} {' / '.join(limits) or 'no limit'}")
    return "\n".join(lines)


def _planned(name: str) -> Handler:
    def handler(args: argparse.Namespace) -> int:
        version = PLANNED[name][1]
        print(f"'bidoctor {name}' is not available yet. It is planned for version {version}.")
        print(f"You are running bi-doctor {__version__}.")
        return 2

    return handler


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="bidoctor",
        description="Diagnostics and monitoring for Blue Iris (not affiliated with Blue Iris).",
    )
    parser.add_argument("--version", action="version", version=f"bi-doctor {__version__}")
    pause = parser.add_mutually_exclusive_group()
    pause.add_argument(
        "--pause", action="store_true", help="wait for Enter before exiting (for shortcuts)"
    )
    pause.add_argument(
        "--pause-on-error", action="store_true", help="wait for Enter only if the command failed"
    )
    sub = parser.add_subparsers(dest="command", metavar="<command>")

    p = sub.add_parser("selftest", help="check that bi-doctor is installed correctly")
    p.add_argument("--json", action="store_true", help="print results as JSON")
    p.set_defaults(handler=_cmd_selftest)

    p = sub.add_parser("scan", help="scan Blue Iris, Windows and the cameras for problems")
    p.add_argument("--seconds", type=int, default=None, help="length of the network test")
    p.add_argument("--no-network", action="store_true", help="skip the network test")
    p.add_argument("--json", action="store_true", help="print results as JSON")
    p.add_argument("--out", type=Path, help="write the report to this folder")
    p.add_argument("--registry", type=Path, help=argparse.SUPPRESS)
    p.add_argument("--log-dir", type=Path, help=argparse.SUPPRESS)
    p.add_argument("--events", type=Path, help=argparse.SUPPRESS)
    p.add_argument("--sysinfo", type=Path, help=argparse.SUPPRESS)
    p.add_argument("--tz-offset", type=int, help=argparse.SUPPRESS)  # minutes, for saved logs
    p.set_defaults(handler=_cmd_scan)

    p = sub.add_parser("setup", help="tag cameras as wired or Wi-Fi and set the location")
    p.add_argument("--registry", type=Path, help=argparse.SUPPRESS)
    p.set_defaults(handler=_cmd_setup)

    p = sub.add_parser("open", help="open the latest report in your browser")
    p.set_defaults(handler=_cmd_open)

    p = sub.add_parser("rules", help="list every check bi-doctor makes")
    p.set_defaults(handler=_cmd_rules)

    p = sub.add_parser("discover", help="show what bi-doctor finds about this Blue Iris install")
    p.add_argument("--json", action="store_true", help="print results as JSON")
    p.add_argument("--no-logs", action="store_true", help="do not read the Blue Iris log files")
    p.add_argument("--registry", type=Path, help=argparse.SUPPRESS)  # saved tree (testing)
    p.add_argument("--log-dir", type=Path, help=argparse.SUPPRESS)
    p.add_argument("--system", action="store_true", help="crash history and Windows information")
    p.add_argument("--events", type=Path, help=argparse.SUPPRESS)  # saved wevtutil XML
    p.add_argument("--sysinfo", type=Path, help=argparse.SUPPRESS)  # saved sysinfo JSON
    p.set_defaults(handler=_cmd_discover)

    for name, (help_text, version) in PLANNED.items():
        p = sub.add_parser(name, help=f"{help_text} (planned for v{version})")
        p.add_argument("rest", nargs=argparse.REMAINDER, help=argparse.SUPPRESS)
        p.set_defaults(handler=_planned(name))
    return parser


def _wait_for_enter() -> None:
    with contextlib.suppress(EOFError):
        input("\nPress Enter to close...")


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command is None:
        parser.print_help()
        code = 0
    else:
        try:
            code = args.handler(args)
        except KeyboardInterrupt:
            code = 130
        except Exception as exc:  # last-resort message for shortcut users
            print(f"bidoctor {args.command} failed: {exc}", file=sys.stderr)
            code = 1
    if args.pause or (args.pause_on_error and code != 0):
        _wait_for_enter()
    return code
