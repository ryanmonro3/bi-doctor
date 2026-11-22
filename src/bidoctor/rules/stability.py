"""Blue Iris and Windows stability rules (crash and event history)."""

from __future__ import annotations

from datetime import timedelta
from statistics import median

from bidoctor.rules.engine import Context, Severity, make, rule
from bidoctor.rules.helpers import sysinfo_section

CAT = "Stability"
WINDOW = timedelta(days=30)


def _recent_crashes(ctx: Context):
    if not ctx.history:
        return []
    now = ctx.current_time()
    return [c for c in ctx.history.unplanned() if now - c.time <= WINDOW]


@rule("STB-001", "Blue Iris crashes", CAT)
def crashes(ctx: Context):
    recent = _recent_crashes(ctx)
    source = "Windows Application log"
    if not recent and ctx.logs and not ctx.history:
        # No event history (for example no permission): fall back to the Blue Iris log.
        cutoff = ctx.logs.last - WINDOW if ctx.logs.last else None
        restarts = [t for t in ctx.logs.restarts if cutoff is None or t >= cutoff]
        if not restarts:
            return
        days = min(30.0, ctx.logs.days)
        per_day = len(restarts) / days if days else 0
        sev = Severity.HIGH if per_day >= 1 else Severity.MEDIUM
        yield make(
            "STB-001",
            sev,
            f"Blue Iris restarted after an unexpected shutdown {len(restarts)} times in "
            f"{days:.0f} days.",
            evidence=[
                f"Source: Blue Iris log ({len(restarts)} 'Restarted after unexpected "
                "shutdown' lines)"
            ],
            fix=_crash_fix(),
        )
        return
    if not recent:
        return
    days = min(30.0, max((ctx.current_time() - min(c.time for c in recent)).days, 1))
    per_day = len(recent) / days
    sev = Severity.HIGH if per_day >= 1 else Severity.MEDIUM if per_day >= 1 / 7 else Severity.LOW
    ups = [c.uptime.total_seconds() / 60 for c in recent if c.uptime]
    ev = [
        f"{len(recent)} crashes in the last {days:.0f} days ({per_day:.1f} per day), "
        f"source: {source}",
        f"Blue Iris version {recent[-1].app_version}",
    ]
    if ups:
        ev.append(
            f"Blue Iris had been running {min(ups):.0f} to {max(ups):.0f} minutes "
            f"(median {median(ups):.0f}) when it crashed"
        )
    yield make(
        "STB-001",
        sev,
        f"BlueIris.exe crashed {len(recent)} times in {days:.0f} days. Windows restarts "
        "the service each time, but recording stops until it is back.",
        evidence=ev,
        fix=_crash_fix(),
    )


def _crash_fix() -> list[str]:
    return [
        "Update Blue Iris to the latest version (Settings > About > Check for update).",
        "Check the other findings: unstable camera streams and memory pressure are common "
        "triggers.",
        "If crashes continue, send the crash details and dump files to Blue Iris support.",
    ]


@rule("STB-002", "Blue Iris keeps crashing at the same place", CAT)
def same_signature(ctx: Context):
    recent = _recent_crashes(ctx)
    if len(recent) < 5:
        return
    counts: dict[str, int] = {}
    for c in recent:
        counts[c.signature] = counts.get(c.signature, 0) + 1
    sig, n = max(counts.items(), key=lambda kv: kv[1])
    share = n / len(recent)
    if share < 0.5:
        return
    same = [c for c in recent if c.signature == sig]
    dumps = sysinfo_section(ctx, "local_dumps")
    ev = [
        f"{n} of {len(recent)} recent crashes ({share:.0%}) at {sig}",
        f"First {same[0].time:%Y-%m-%d %H:%M} UTC, last {same[-1].time:%Y-%m-%d %H:%M} UTC",
        f"Version {same[-1].app_version}",
    ]
    others = sorted(((s, k) for s, k in counts.items() if s != sig), key=lambda x: -x[1])[:3]
    if others:
        ev.append("Other crash locations: " + ", ".join(f"{s} ({k})" for s, k in others))
    if dumps and dumps.get("folder"):
        ev.append(f"Crash dumps are saved in {dumps['folder']}")
    yield make(
        "STB-002",
        Severity.HIGH,
        "Most crashes happen at the same instruction inside Blue Iris. A crash that "
        "repeats at one code location points to a software bug rather than failing "
        "hardware; only the Blue Iris developers can fix it, but you can often make it "
        "happen less.",
        evidence=ev,
        fix=[
            "Update Blue Iris; if the problem continues, report it to Blue Iris support with "
            "the crash location above and a crash dump.",
            "Reduce likely triggers: fix cameras that drop often and Wi-Fi links that are "
            "overloaded (see network findings).",
            "Change one thing at a time and give it a few days so you can tell what helped.",
        ],
    )


@rule("STB-003", "Windows shut down unexpectedly", CAT)
def unexpected_shutdown(ctx: Context):
    if not ctx.history:
        return
    now = ctx.current_time()
    bad = [s for s in ctx.history.shutdowns if s.kind == "unexpected" and now - s.time <= WINDOW]
    if bad:
        yield make(
            "STB-003",
            Severity.HIGH,
            f"Windows restarted without shutting down cleanly {len(bad)} times in 30 days "
            "(power loss, a hard hang or a blue screen).",
            evidence=[f"{s.time:%Y-%m-%d %H:%M} UTC ({s.detail})" for s in bad[-5:]],
            fix=[
                "Check the power supply and consider a UPS.",
                "Look in Event Viewer > System around these times for BugCheck (blue "
                "screen) or hardware errors (WHEA-Logger).",
            ],
        )


@rule("STB-004", "Windows ran low on memory", CAT)
def low_memory(ctx: Context):
    if not ctx.history:
        return
    now = ctx.current_time()
    events = [t for t in ctx.history.low_memory if now - t <= timedelta(days=90)]
    if not events:
        return
    ev = [f"{len(events)} low-virtual-memory warnings in the last 90 days"]
    pf = sysinfo_section(ctx, "pagefile")
    os_ = sysinfo_section(ctx, "os")
    if pf:
        sizes = ", ".join(f"{f.get('allocated_mb')} MB" for f in pf.get("files", []))
        ev.append(f"Page file: {'system managed' if pf.get('automatic') else 'fixed'}, {sizes}")
    if os_:
        ev.append(f"Installed memory: {os_.get('ram_gb')} GB")
    yield make(
        "STB-004",
        Severity.MEDIUM,
        "Windows warned that it was running out of memory. Blue Iris can crash or stop "
        "recording when memory runs out.",
        evidence=ev,
        fix=[
            "Let Windows manage the page file size (System > About > Advanced system "
            "settings > Performance > Advanced > Virtual memory).",
            "Use sub streams so Blue Iris decodes less, and close other programs on the PC.",
            "Consider adding RAM.",
        ],
    )


@rule("STB-005", "Crash dumps are not being saved", CAT)
def no_dumps(ctx: Context):
    if len(_recent_crashes(ctx)) < 3 or "local_dumps" not in ctx.sysinfo:
        return
    if ctx.sysinfo.get("local_dumps"):
        return
    yield make(
        "STB-005",
        Severity.LOW,
        "Blue Iris crashes, but Windows is not set up to keep a crash dump. Blue Iris "
        "support needs a dump to find the cause.",
        evidence=["No LocalDumps setting for BlueIris.exe"],
        fix=[
            "In an elevated Command Prompt run:",
            r'reg add "HKLM\SOFTWARE\Microsoft\Windows\Windows Error Reporting\LocalDumps'
            r'\BlueIris.exe" /v DumpFolder /t REG_EXPAND_SZ /d "C:\CrashDumps" /f',
            r'reg add "HKLM\SOFTWARE\Microsoft\Windows\Windows Error Reporting\LocalDumps'
            r'\BlueIris.exe" /v DumpType /t REG_DWORD /d 2 /f',
            r'reg add "HKLM\SOFTWARE\Microsoft\Windows\Windows Error Reporting\LocalDumps'
            r'\BlueIris.exe" /v DumpCount /t REG_DWORD /d 10 /f',
            "These are the values the Blue Iris guide suggests, with a fixed folder that "
            "works whether Blue Iris runs as a service or on the desktop. A full dump is "
            "about the size of Blue Iris's memory use, so keep room for 10 on that drive.",
        ],
    )
