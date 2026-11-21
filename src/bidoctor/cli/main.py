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
