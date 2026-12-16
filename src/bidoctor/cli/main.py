"""Command-line entry point.

Every command is a thin wrapper around a function in bidoctor.core (or another
library module), so a future UI can call the same functions without
duplicating logic.
"""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import os
import sys
from collections.abc import Callable, Sequence
from pathlib import Path

from bidoctor import __version__, build
from bidoctor.core import selftest

Handler = Callable[[argparse.Namespace], int]

# Commands that exist in the plan but are not implemented yet: name -> (help, version).
PLANNED: dict[str, tuple[str, str]] = {}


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


def _print_coverage(ctx) -> None:
    """What the scan could not see, so that "no finding" is not read as "healthy"."""
    from collections import Counter

    from bidoctor.rules.coverage import camera_states, unevaluated

    if ctx.api is not None:
        states = camera_states(ctx)
        n = Counter(c["state"] for c in states)
        parts = [f"{n[k]} {label}" for k, label in (("healthy", "healthy"),
                 ("no_signal", "no signal"), ("paused", "paused"),
                 ("unobservable", "not observed")) if n[k]]  # fmt: skip
        if parts:
            print("Live cameras: " + ", ".join(parts) + ".")
        for c in states:
            if c["state"] == "unobservable":
                print(f"  {c['name']}: not observed ({c['reason']})")
    by_reason: dict[str, list[str]] = {}
    for rule_id, reason in sorted(unevaluated(ctx).items()):
        by_reason.setdefault(reason, []).append(rule_id)
    for reason, ids in by_reason.items():
        print(f"Not checked because {reason}: {', '.join(ids)}")


@contextlib.contextmanager
def _monitor_store(paths):
    """The monitor's store, read-only, when the monitor has one; otherwise None. A store
    that cannot be opened is skipped: the scan works without it."""
    if paths is None:
        yield None
        return
    from bidoctor.monitor.store import Store, StoreError, default_path

    path = default_path(paths)
    st = None
    if path.is_file():
        try:
            st = Store(path, readonly=True)
        except StoreError, OSError:
            st = None
    try:
        yield st
    finally:
        if st is not None:
            st.close()


def _cmd_scan(args: argparse.Namespace) -> int:
    from datetime import timedelta, timezone

    from bidoctor.core.paths import Paths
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
    offline = any((args.registry, args.log_dir, args.events, args.sysinfo))
    try:
        with _monitor_store(None if offline else Paths.default()) as store:
            inputs.store = store  # the camera's usual frame rate for API-002, if monitored
            result = run_scan(
                inputs,
                out_dir=args.out,
                progress=None if quiet else lambda m: print(f"... {m}", flush=True),
            )
            # Printed while the store is open: the coverage asks it whether the monitor
            # has history (API-005, STO-005, SYS-007).
            return _print_scan(args, result)
    except RegistryNotFound as exc:
        print(f"Blue Iris was not found on this PC: {exc}", file=sys.stderr)
        return 1
    except PermissionError as exc:
        print(f"Permission denied ({exc}). Run bidoctor as administrator.", file=sys.stderr)
        return 1


def _print_scan(args: argparse.Namespace, result) -> int:
    if args.json:
        print(json.dumps(result.to_dict(), indent=2, default=str))
        return 0
    c = result.counts()
    print(
        f"\nFound {len(result.active)} issues: {c['high']} high, {c['medium']} medium, "
        f"{c['low']} low, {c['info']} info." + (f" {c['muted']} muted." if c["muted"] else "")
    )
    for f in result.active:
        subject = f" ({f.subject})" if f.subject else ""
        print(f"  [{MARK[f.severity.label]}] {f.title}{subject}")
    if result.muted:
        print("Muted (see 'bidoctor rules'):")
        for f in result.muted:
            until = f" until {f.muted_until}" if f.muted_until else ""
            print(f"  [muted{until}] {f.title}" + (f" ({f.subject})" if f.subject else ""))
    _print_coverage(result.context)
    for n in result.notes:
        print(f"Note: {n}")
    for e in result.errors:
        print(f"Rule {e.rule_id} failed: {e.error}")
    if result.report_dir:
        print(f"\nFull report: {result.report_dir / 'findings.html'}")
        print("Open it in the bi-doctor app (Reports), or with 'bidoctor open'.")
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
    if not args.registry:
        return _offer_monitor()
    return 0


def _offer_monitor() -> int:
    """The end of setup: offer the background monitor if it is not installed (default no)."""
    from bidoctor.cli.monitor_cmd import offer_install
    from bidoctor.core.paths import Paths
    from bidoctor.monitor import task

    if task.is_installed() is not False or not task.is_admin():
        return 0
    print("\n4. Background monitor (optional)")
    try:
        offer_install(Paths.default(), input, print)
    except task.TaskError as exc:
        print(exc, file=sys.stderr)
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


def _cmd_set_credentials(args: argparse.Namespace) -> int:
    import getpass

    from bidoctor.api.client import LOCK_FILE, LoginGuard
    from bidoctor.core import secrets
    from bidoctor.core.paths import Paths

    if args.remove:
        removed = secrets.delete()
        print("Saved Blue Iris user removed." if removed else "No Blue Iris user was saved.")
        return 0
    print("bi-doctor needs a Blue Iris user to read live camera status.")
    print("Use a user WITHOUT administrator rights (Blue Iris: Settings > Users).")
    print("The password is encrypted with Windows DPAPI and readable only by administrators.\n")
    username = (args.user or input("Blue Iris user name: ")).strip()
    if not username:
        print("No user name entered; nothing saved.")
        return 1
    password = getpass.getpass("Password (not shown): ")
    if not password:
        print("No password entered; nothing saved.")
        return 1
    try:
        path = secrets.save(secrets.Credentials(username, password))
    except secrets.SecretError as exc:
        print(exc, file=sys.stderr)
        return 1
    LoginGuard(Paths.default().data / LOCK_FILE).reset()  # new password: allow a fresh try
    print(f"Saved to {path}.")
    print("Run 'bidoctor api-probe' to test it.")
    return 0


def _cmd_api_probe(args: argparse.Namespace) -> int:
    from bidoctor.api.client import BlueIrisApi
    from bidoctor.api.snapshot import take_snapshot
    from bidoctor.core import secrets
    from bidoctor.discovery import model, registry

    try:
        creds = secrets.load()
    except secrets.SecretError as exc:
        print(exc, file=sys.stderr)
        return 1
    if creds is None:
        print("No Blue Iris user saved. Run 'bidoctor set-credentials' first.")
        return 1
    bi = model.from_tree(registry.read_windows_registry())
    port = args.port or bi.web.port
    if not port:
        print("The Blue Iris web server port is unknown; pass --port.", file=sys.stderr)
        return 1
    snap = take_snapshot(BlueIrisApi.local(port, creds))
    if args.json:
        print(json.dumps(snap.to_dict(), indent=2))
        return 0 if snap.ok else 1
    if not snap.ok:
        print(f"Login failed: {snap.error}")
        return 1
    print(
        f"Logged in as {creds.username} on port {port}"
        + (" (administrator)" if snap.admin else " (limited user)")
    )
    if snap.server_version:
        print(f"Blue Iris {snap.server_version}")
    for cmd, state in snap.commands.items():
        print(f"  {cmd:<8} {state}")
    if snap.status:
        print("  status: " + ", ".join(f"{k}={v}" for k, v in snap.status.items()))
    print(f"\nCameras ({len(snap.cameras)}):")
    for c in snap.cameras:
        state = "no signal" if c.no_signal else ("paused" if c.paused else "ok")
        if not c.enabled:
            state = "disabled"
        fps = f"{c.fps:g} fps" if c.fps is not None else "- fps"
        print(f"  {c.display_name:<24} {state:<10} {fps}")
    return 0


def _cmd_rules(args: argparse.Namespace) -> int:
    from datetime import date

    from bidoctor.core import config as config_mod
    from bidoctor.rules.engine import iter_rules

    cfg = config_mod.load()
    today = date.today()
    rules = list(iter_rules())
    if args.json:
        out = []
        for r in rules:
            s = cfg.rules.get(r.rule_id)
            out.append(
                {
                    "rule_id": r.rule_id,
                    "category": r.category,
                    "title": r.title,
                    "enabled": s.enabled if s else True,
                    "muted": bool(s and s.is_muted(today)),
                    "thresholds": {
                        k: {"default": v, "value": (s.thresholds.get(k, v) if s else v)}
                        for k, v in r.thresholds.items()
                    },
                }
            )
        print(json.dumps(out, indent=2))
        return 0
    for r in rules:
        s = cfg.rules.get(r.rule_id)
        state = _rule_state(s, r.thresholds, today)
        print(f"{r.rule_id}  {r.category:<13} {r.title}{'  [' + state + ']' if state else ''}")
        if args.thresholds and r.thresholds:
            for name, default in r.thresholds.items():
                value = s.thresholds.get(name, default) if s else default
                changed = f" (default {default:g})" if value != default else ""
                print(f"           {name} = {value:g}{changed}")
    keys = sorted(k for k in cfg.rules if "@" in k)
    if keys:
        print("\nSingle findings:")
        for k in keys:
            print(f"  {k}  [{_rule_state(cfg.rules[k], {}, today) or 'no change'}]")
    print(
        "\nTurn a check off or on: bidoctor rules off|on <ID>. Change a threshold: "
        "bidoctor rules set <ID> <name> <value>\n(see them with --thresholds). "
        "Mute a finding: bidoctor mute <key or ID>."
    )
    return 0


def _rule_state(s, defaults: dict, today) -> str:
    if s is None:
        return ""
    parts = []
    if not s.enabled:
        parts.append("off")
    if s.muted is False:
        parts.append("not muted")
    elif s.muted:
        if s.is_muted(today):
            parts.append(f"muted until {s.muted_until}" if s.muted_until else "muted")
        else:
            parts.append(f"mute ended {s.muted_until}")
    changed = {k: v for k, v in s.thresholds.items() if defaults.get(k) != v}
    if changed:
        parts.append(", ".join(f"{k}={v:g}" for k, v in sorted(changed.items())))
    return "; ".join(parts)


def _edit_config(change: Callable) -> int:
    """Load config.json, apply ``change(cfg)`` (returns a message), save, print."""
    from bidoctor.core import config as config_mod

    try:
        cfg = config_mod.load()
        message = change(cfg)
        cfg.prune_rules()
        config_mod.save(cfg)
    except (ValueError, config_mod.ConfigError) as exc:
        print(exc, file=sys.stderr)
        return 1
    except PermissionError as exc:
        print(f"Permission denied ({exc}). Run bidoctor as administrator.", file=sys.stderr)
        return 1
    print(message)
    return 0


def _check_id(key: str) -> str:
    """Validate a check ID or finding key against the known checks; returns the ID."""
    from bidoctor.core.config import RULE_KEY
    from bidoctor.rules.engine import iter_rules

    key = key.strip()
    if not RULE_KEY.match(key):
        raise ValueError(
            f"'{key}' is not a check ID (like NET-001) or a finding key (like "
            "NET-001@camera:pool). Keys are shown in the scan report."
        )
    rule_id = key.split("@")[0]
    if rule_id not in {r.rule_id for r in iter_rules()}:
        raise ValueError(f"There is no check {rule_id}. 'bidoctor rules' lists them.")
    return rule_id


def _cmd_rules_toggle(args: argparse.Namespace) -> int:
    on = args.rules_action == "on"

    def change(cfg):
        rule_id = _check_id(args.rule_id)
        if rule_id != args.rule_id.strip():
            raise ValueError("Only whole checks can be turned off; use 'bidoctor mute' for one.")
        cfg.rule_setting(rule_id).enabled = on
        return f"{rule_id} turned {'on' if on else 'off'}. It applies from the next scan."

    return _edit_config(change)


def _cmd_rules_set(args: argparse.Namespace) -> int:
    from bidoctor.rules.engine import REGISTRY

    def change(cfg):
        rule_id = _check_id(args.rule_id)
        known = REGISTRY[rule_id].thresholds
        if args.name not in known:
            have = ", ".join(sorted(known)) or "no thresholds"
            raise ValueError(f"{rule_id} has no threshold '{args.name}' (it has: {have}).")
        if args.value < 0:
            raise ValueError("Thresholds must be 0 or more.")
        s = cfg.rule_setting(rule_id)
        if args.value == known[args.name]:
            s.thresholds.pop(args.name, None)
            return f"{rule_id} {args.name} is back to its default, {args.value:g}."
        s.thresholds[args.name] = args.value
        return f"{rule_id} {args.name} set to {args.value:g} (default {known[args.name]:g})."

    return _edit_config(change)


def _cmd_rules_reset(args: argparse.Namespace) -> int:
    def change(cfg):
        rule_id = _check_id(args.rule_id)
        s = cfg.rules.get(rule_id)
        if s is None:
            return f"{rule_id} already uses its defaults."
        if args.name:
            s.thresholds.pop(args.name, None)
            return f"{rule_id} {args.name} is back to its default."
        s.thresholds.clear()
        s.enabled = True
        return f"{rule_id} is on, with default thresholds. Mutes are unchanged."

    return _edit_config(change)


def _cmd_mute(args: argparse.Namespace) -> int:
    from datetime import date, timedelta

    def change(cfg):
        _check_id(args.key)
        key = args.key.strip()
        until = None
        if args.days is not None:
            if args.days < 1:
                raise ValueError("--days must be 1 or more.")
            until = date.today() + timedelta(days=args.days)
        elif args.until:
            try:
                until = date.fromisoformat(args.until)
            except ValueError:
                raise ValueError("--until must be a date like 2026-12-31.") from None
            if until < date.today():
                raise ValueError(f"{until} is in the past.")
        s = cfg.rule_setting(key)
        s.muted, s.muted_until, s.reason = True, until, args.reason or s.reason
        what = "every finding of this check" if "@" not in key else "this finding"
        return f"Muted {key} ({what}) " + (f"until {until}." if until else "until you unmute it.")

    return _edit_config(change)


def _cmd_unmute(args: argparse.Namespace) -> int:
    def change(cfg):
        _check_id(args.key)
        key = args.key.strip()
        s = cfg.rules.get(key)
        parent = cfg.rules.get(key.split("@")[0]) if "@" in key else None
        if parent and parent.muted:
            # The whole check is muted: keep that, but show this one finding again.
            cfg.rule_setting(key).muted, cfg.rules[key].muted_until = False, None
            return f"{key} will be shown again; the rest of {key.split('@')[0]} stays muted."
        if s is None or s.muted is None:
            return f"{key} was not muted."
        s.muted, s.muted_until, s.reason = None, None, ""
        return f"{key} is no longer muted."

    return _edit_config(change)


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
        first, last = h.first_event.astimezone(), h.last_event.astimezone()
        lines.append(f"  Events cover {first:%Y-%m-%d} to {last:%Y-%m-%d} (this PC's time)")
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
    parser.add_argument("--version", action="version", version=f"bi-doctor {build.describe()}")
    pause = parser.add_mutually_exclusive_group()
    pause.add_argument(
        "--pause", action="store_true", help="wait for Enter before exiting (for shortcuts)"
    )
    pause.add_argument(
        "--pause-on-error", action="store_true", help="wait for Enter only if the command failed"
    )
    pause.add_argument(
        "--message-box",
        action="store_true",
        help="no console: show the output in a message box if the command failed (for "
        "shortcuts that run without a window)",
    )
    parser.add_argument(
        "--home", metavar="FOLDER", help="bi-doctor's data folder (set by the shortcuts)"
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

    p = sub.add_parser(
        "set-credentials", help="save the Blue Iris user bi-doctor uses for live checks"
    )
    p.add_argument("--user", help="Blue Iris user name (you are asked for the password)")
    p.add_argument("--remove", action="store_true", help="delete the saved user and password")
    p.set_defaults(handler=_cmd_set_credentials)

    p = sub.add_parser("api-probe", help="test the saved Blue Iris user against the web API")
    p.add_argument("--port", type=int, help="web server port (default: from Blue Iris settings)")
    p.add_argument("--json", action="store_true", help="print results as JSON")
    p.set_defaults(handler=_cmd_api_probe)

    p = sub.add_parser("rules", help="list the checks; turn them off or change thresholds")
    p.add_argument("--thresholds", action="store_true", help="also show each check's thresholds")
    p.add_argument("--json", action="store_true", help="print as JSON")
    p.set_defaults(handler=_cmd_rules)
    rsub = p.add_subparsers(dest="rules_action", metavar="<action>")
    for action, text in (("off", "turn a check off"), ("on", "turn a check back on")):
        a = rsub.add_parser(action, help=text)
        a.add_argument("rule_id", help="check ID, for example NET-004")
        a.set_defaults(handler=_cmd_rules_toggle)
    a = rsub.add_parser("set", help="change a check's threshold")
    a.add_argument("rule_id", help="check ID, for example NET-003")
    a.add_argument("name", help="threshold name (see 'bidoctor rules --thresholds')")
    a.add_argument("value", type=float, help="new value")
    a.set_defaults(handler=_cmd_rules_set)
    a = rsub.add_parser("reset", help="turn a check on and restore its default thresholds")
    a.add_argument("rule_id", help="check ID")
    a.add_argument("name", nargs="?", help="only this threshold")
    a.set_defaults(handler=_cmd_rules_reset)

    p = sub.add_parser("mute", help="stop counting a finding (or a whole check) as a problem")
    p.add_argument("key", help="finding key from the report (NET-001@camera:pool) or check ID")
    when = p.add_mutually_exclusive_group()
    when.add_argument("--days", type=int, help="mute for this many days")
    when.add_argument("--until", help="mute until this date (YYYY-MM-DD)")
    p.add_argument("--reason", help="why, shown in reports")
    p.set_defaults(handler=_cmd_mute)

    p = sub.add_parser("unmute", help="count a muted finding or check again")
    p.add_argument("key", help="finding key or check ID")
    p.set_defaults(handler=_cmd_unmute)

    p = sub.add_parser("discover", help="show what bi-doctor finds about this Blue Iris install")
    p.add_argument("--json", action="store_true", help="print results as JSON")
    p.add_argument("--no-logs", action="store_true", help="do not read the Blue Iris log files")
    p.add_argument("--registry", type=Path, help=argparse.SUPPRESS)  # saved tree (testing)
    p.add_argument("--log-dir", type=Path, help=argparse.SUPPRESS)
    p.add_argument("--system", action="store_true", help="crash history and Windows information")
    p.add_argument("--events", type=Path, help=argparse.SUPPRESS)  # saved wevtutil XML
    p.add_argument("--sysinfo", type=Path, help=argparse.SUPPRESS)  # saved sysinfo JSON
    p.set_defaults(handler=_cmd_discover)

    from bidoctor.cli import app_cmd, compare_cmd, dashboard_cmd, incident_cmd, monitor_cmd

    monitor_cmd.add_parser(sub)
    incident_cmd.add_parsers(sub)
    dashboard_cmd.add_parser(sub)
    compare_cmd.add_parser(sub)
    app_cmd.add_parser(sub)

    for name, (help_text, version) in PLANNED.items():
        p = sub.add_parser(name, help=f"{help_text} (planned for v{version})")
        p.add_argument("rest", nargs=argparse.REMAINDER, help=argparse.SUPPRESS)
        p.set_defaults(handler=_planned(name))
    return parser


def _wait_for_enter() -> None:
    with contextlib.suppress(EOFError):
        input("\nPress Enter to close...")


def _configure_clock() -> None:
    """Times are shown on the clock chosen in config.json (24 hours if unreadable)."""
    from bidoctor.core import config, timefmt
    from bidoctor.core.paths import Paths

    try:
        timefmt.configure(config.load(Paths.default()).clock)
    except Exception:  # noqa: BLE001 - a broken config is reported by the commands
        timefmt.configure(None)


def _message_box(text: str) -> None:
    """A Windows message box (shortcuts that run without a console window)."""
    if sys.platform != "win32":
        return
    import ctypes

    MB_ICONERROR, MB_SETFOREGROUND = 0x10, 0x10000
    ctypes.windll.user32.MessageBoxW(None, text, "bi-doctor", MB_ICONERROR | MB_SETFOREGROUND)


def main(argv: Sequence[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    parser = build_parser()
    if "--message-box" in argv:
        # pythonw has no console: keep what is printed (argument errors too), and show it
        # in a message box if the command fails.
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            try:
                args = parser.parse_args(argv)
                _set_home(args)
                code = _run(parser, args)
            except SystemExit as exc:
                code = exc.code if isinstance(exc.code, int) else 1
        if code != 0:
            text = out.getvalue().strip() or f"bidoctor failed (exit code {code})."
            _message_box(text[-3000:])
        return code
    args = parser.parse_args(argv)
    _set_home(args)
    code = _run(parser, args)
    if args.pause or (args.pause_on_error and code != 0):
        _wait_for_enter()
    return code


def _set_home(args: argparse.Namespace) -> None:
    if args.home:
        os.environ["BIDOCTOR_HOME"] = args.home


def _run(parser: argparse.ArgumentParser, args: argparse.Namespace) -> int:
    _configure_clock()
    if args.command is None:
        parser.print_help()
        code = 0
    else:
        try:
            code = args.handler(args)
        except KeyboardInterrupt:
            code = 130
        except Exception as exc:  # last-resort message for shortcut users
            import sqlite3

            if isinstance(exc, sqlite3.DatabaseError):  # a damaged page found while reading
                print(
                    f"The monitor's data could not be read ({exc}). The monitor checks the "
                    "file when it starts and moves a damaged one aside: restart Windows, or "
                    "run 'bidoctor monitor uninstall' then 'bidoctor monitor install'.",
                    file=sys.stderr,
                )
            else:
                print(f"bidoctor {args.command} failed: {exc}", file=sys.stderr)
            code = 1
    return code
