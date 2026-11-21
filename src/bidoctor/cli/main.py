"""Command-line entry point.

Every command is a thin wrapper around a function in bidoctor.core (or another
library module), so a future UI can call the same functions without
duplicating logic.
"""

from __future__ import annotations

import argparse
from collections.abc import Sequence

from bidoctor import __version__


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="bidoctor",
        description="Diagnostics and monitoring for Blue Iris (not affiliated with Blue Iris).",
    )
    parser.add_argument("--version", action="version", version=f"bi-doctor {__version__}")
    parser.add_subparsers(dest="command", metavar="<command>")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command is None:
        parser.print_help()
        return 0
    return 0
