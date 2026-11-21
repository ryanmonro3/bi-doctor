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
    "scan": ("scan this Blue Iris installation and list findings", "0.1"),
    "setup": ("first-run setup: camera tags, location, options", "0.1"),
    "open": ("open the latest report", "0.1"),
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


def _cmd_discover(args: argparse.Namespace) -> int:
    from bidoctor.core.discover import discover
    from bidoctor.discovery.registry import RegistryNotFound, load_tree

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

    p = sub.add_parser("discover", help="show what bi-doctor finds about this Blue Iris install")
    p.add_argument("--json", action="store_true", help="print results as JSON")
    p.add_argument("--no-logs", action="store_true", help="do not read the Blue Iris log files")
    p.add_argument("--registry", type=Path, help=argparse.SUPPRESS)  # saved tree (testing)
    p.add_argument("--log-dir", type=Path, help=argparse.SUPPRESS)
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
