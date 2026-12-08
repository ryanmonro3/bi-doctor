"""Blue Iris and Windows stability rules (crash and event history)."""

from __future__ import annotations

from bisect import bisect_right
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from statistics import median

from bidoctor.core import timefmt
from bidoctor.rules.engine import Context, Severity, make, rule
from bidoctor.rules.helpers import (
    count_by,
    pc_time,
    plural,
    recent_items,
    span_line,
    sysinfo_section,
)

CAT = "Stability"
WINDOW = timedelta(days=30)


def _recent_crashes(ctx: Context):
    if not ctx.history:
        return []
    now = ctx.current_time()
    return [c for c in ctx.history.unplanned() if now - c.time <= WINDOW]


# After an update, crashes are judged on the new version. With none since, the finding
# is resolved once the new version has run this long: at least QUIET_MIN, and at least
# twice the usual gap between crashes before the update.
QUIET_MIN = timedelta(days=3)


@dataclass
class VersionSplit:
    version: str
    since: datetime  # UTC, first start of the running version
    before: list  # crashes in the window before it
    after: list  # crashes since
    quiet_needed: timedelta


def version_split(ctx: Context, recent: list) -> VersionSplit | None:
    """Split the window's crashes at the first start of the running Blue Iris version,
    if that start is inside the window (the version changed recently)."""
    if not recent or not ctx.bi or not ctx.bi.version or not ctx.logs:
        return None
    started = ctx.logs.version_first_started.get(ctx.bi.version)
    if started is None:
        return None
    since = ctx.aware(started).astimezone(UTC)
    ordered = sorted(recent, key=lambda c: c.time)
    before = [c for c in ordered if c.time < since]
    if not before:
        return None
    after = [c for c in ordered if c.time >= since]
    gaps = [b.time - a.time for a, b in zip(before, before[1:], strict=False)]
    need = max(QUIET_MIN, 2 * median(gaps)) if gaps else QUIET_MIN
    return VersionSplit(ctx.bi.version, since, before, after, need)


def _crashes(n: int) -> str:
    return "1 crash" if n == 1 else f"{n} crashes"


def _span(d: timedelta) -> str:
    hours = d.total_seconds() / 3600
    return plural(round(hours), "hour") if hours < 48 else plural(round(hours / 24), "day")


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
    split = version_split(ctx, recent)
    if split:
        yield from _crashes_since_update(ctx, split)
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


def _crashes_since_update(ctx: Context, split: VersionSplit):
    now = ctx.current_time()
    running = now - split.since
    old = split.before
    old_version = old[-1].app_version or "the previous version"
    old_days = max(1, round((split.since - old[0].time).total_seconds() / 86400))
    ev = [
        f"Blue Iris {split.version} first started {timefmt.stamp(split.since.astimezone())} "
        f"({_span(running)} ago)",
        f"Before that: {_crashes(len(old))} on {old_version} in {plural(old_days, 'day')} "
        "(Windows Application log)",
    ]
    if not split.after:
        if running >= split.quiet_needed:
            return  # resolved: the new version has run long enough without a crash
        yield make(
            "STB-001",
            Severity.LOW,
            f"No Blue Iris crash since updating to {split.version} {_span(running)} ago, after "
            f"{_crashes(len(old))} on {old_version}. bi-doctor treats the crashes as "
            f"fixed after {_span(split.quiet_needed)} without one.",
            evidence=ev,
            fix=[
                "Nothing to do yet: leave Blue Iris running and change one thing at a time, so "
                "you can tell whether the update helped.",
            ],
        )
        return
    days = max(running.total_seconds() / 86400, 1.0)
    per_day = len(split.after) / days
    sev = Severity.HIGH if per_day >= 1 else Severity.MEDIUM if per_day >= 1 / 7 else Severity.LOW
    ev.append(f"Since then: {_crashes(len(split.after))} ({per_day:.1f} per day)")
    ups = [c.uptime.total_seconds() / 60 for c in split.after if c.uptime]
    if ups:
        ev.append(
            f"Blue Iris had been running {min(ups):.0f} to {max(ups):.0f} minutes "
            f"(median {median(ups):.0f}) when it crashed"
        )
    yield make(
        "STB-001",
        sev,
        f"BlueIris.exe crashed {plural(len(split.after), 'time')} since updating to "
        f"{split.version} {_span(running)} ago, after {_crashes(len(old))} on "
        f"{old_version}. Windows restarts the service each time, but recording stops until "
        "it is back.",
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
    split = version_split(ctx, recent)
    if split:
        recent = split.after  # the old version's crash location says little about the new one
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
        f"First {pc_time(ctx, same[0].time)}, last {pc_time(ctx, same[-1].time)} (this PC's time)",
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
            evidence=[f"{pc_time(ctx, s.time)} ({s.detail}; this PC's time)" for s in bad[-5:]],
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


SYSTEM_EVENT_LABELS = {
    "hardware_error": "Uncorrected hardware errors (WHEA)",
    "hardware_corrected": "Corrected hardware errors (WHEA)",
    "display_reset": "Graphics driver resets (Display 4101)",
    "disk_error": "Disk or storage driver errors",
}
SYSTEM_EVENT_FIX = {
    "hardware_error": "Windows recorded hardware errors it could not correct. Event Viewer > "
    "System > WHEA-Logger names the part (processor, memory, PCIe device). Run Windows "
    "Memory Diagnostic, check temperatures and the power supply, and update the BIOS.",
    "hardware_corrected": "Many corrected hardware errors can be the first sign of failing "
    "memory, a processor problem or a PCIe device. Check the WHEA-Logger events in Event "
    "Viewer and update the BIOS and chipset drivers.",
    "display_reset": "The graphics driver stopped responding and Windows reset it. Update the "
    "graphics driver from the PC or chip maker. If Blue Iris uses hardware decoding, turning "
    "it off for a few days shows whether it is involved.",
    "disk_error": "Windows logged disk or storage errors. Check the disk's health (STO-003), "
    "its cable and the storage driver, and back up recordings you need.",
}


@rule(
    "STB-006",
    "Windows reported hardware errors or graphics driver resets",
    CAT,
    thresholds={"min_corrected": 10, "near_crash_s": 300},
)
def system_log_errors(ctx: Context):
    events = []
    cutoff = ctx.current_time() - WINDOW
    for e in sysinfo_section(ctx, "system_events") or []:
        kind, when = e.get("kind"), _utc(e.get("time"))
        if kind in SYSTEM_EVENT_LABELS and when and when >= cutoff:
            events.append((when, kind))
    if not events:
        return
    counts: dict[str, int] = {}
    for _, kind in events:
        counts[kind] = counts.get(kind, 0) + 1
    if counts.get("hardware_corrected", 0) < ctx.threshold("STB-006", "min_corrected"):
        counts.pop("hardware_corrected", None)
    if not counts:
        return
    near = timedelta(seconds=ctx.threshold("STB-006", "near_crash_s"))
    crashes = sorted(c.time for c in _recent_crashes(ctx))
    ev = []
    for kind in SYSTEM_EVENT_LABELS:
        if kind not in counts:
            continue
        times = [t for t, k in events if k == kind]
        before = sum(
            1
            for t in times
            if (i := bisect_right(crashes, t)) < len(crashes) and crashes[i] - t <= near
        )
        line = f"{SYSTEM_EVENT_LABELS[kind]}: {counts[kind]} in the last 30 days"
        if crashes:
            line += f", {before} followed by a Blue Iris crash within {near.seconds // 60} minutes"
        ev.append(line)
    sev = Severity.MEDIUM
    if "hardware_error" in counts:
        sev = Severity.HIGH
    elif set(counts) == {"hardware_corrected"}:
        sev = Severity.LOW
    yield make(
        "STB-006",
        sev,
        "Windows logged hardware or driver problems in the last 30 days. Faulty hardware, "
        "graphics driver resets and disk errors can freeze or crash Blue Iris and look like "
        "a Blue Iris problem.",
        evidence=ev,
        fix=[SYSTEM_EVENT_FIX[k] for k in SYSTEM_EVENT_LABELS if k in counts],
    )


def _utc(text) -> datetime | None:
    try:
        t = datetime.fromisoformat(str(text).replace("Z", "+00:00"))
    except ValueError:
        return None
    return t if t.tzinfo else None


# Cameras reconnect when Blue Iris starts; those reconnects are not dropouts.
STARTUP_GRACE = timedelta(minutes=2)


def _coverage(times: list[datetime], window: float, start: datetime, end: datetime) -> float:
    """Share of [start, end] that lies within ``window`` seconds after one of ``times``."""
    span = (end - start).total_seconds()
    if span <= 0:
        return 0.0
    covered, cur_s, cur_e = 0.0, None, None
    for t in times:
        s, e = t.timestamp(), min(t.timestamp() + window, end.timestamp())
        if cur_e is None or s > cur_e:
            if cur_e is not None:
                covered += cur_e - cur_s
            cur_s, cur_e = s, e
        else:
            cur_e = max(cur_e, e)
    if cur_e is not None:
        covered += cur_e - cur_s
    return covered / span


def _after_start(starts: list[datetime], t: datetime) -> bool:
    i = bisect_right(starts, t)
    return bool(i) and t - starts[i - 1] <= STARTUP_GRACE


@rule(
    "STB-007",
    "Blue Iris crashes soon after a camera's stream drops",
    CAT,
    thresholds={"window_s": 10, "min_crashes": 5, "min_ratio": 5},
)
def crash_after_dropout(ctx: Context):
    """Timing evidence, not proof of cause: crashes that follow a camera's stream loss
    or reconnect within ``window_s`` seconds, against how many would by chance."""
    logs = ctx.logs
    if not logs or not ctx.history or not logs.first or not logs.last:
        return
    window = ctx.threshold("STB-007", "window_s")
    min_n = ctx.threshold("STB-007", "min_crashes")
    min_ratio = ctx.threshold("STB-007", "min_ratio")
    end = ctx.aware(logs.last)
    start = max(ctx.aware(logs.first), ctx.current_time() - WINDOW)
    split = version_split(ctx, _recent_crashes(ctx))
    if split:  # after an update, crashes and dropouts are compared on the new version only
        start = max(start, split.since)
    if end <= start:
        return
    crashes = sorted(c.time for c in ctx.history.unplanned() if start <= c.time <= end)
    if not crashes or len(crashes) < min_n:
        return
    starts = sorted(ctx.aware(t) for t in logs.starts)
    days = (end - start).total_seconds() / 86400
    for log_name, sig in sorted(logs.signal.items()):
        marks = sorted(
            [(ctx.aware(t), "loss") for t in sig.losses]
            + [(ctx.aware(t), "reconnect") for t in sig.restores]
        )
        marks = [(t, k) for t, k in marks if start <= t <= end and not _after_start(starts, t)]
        if not marks:
            continue
        times = [t for t, _ in marks]
        hits = []
        for c in crashes:
            i = bisect_right(times, c)
            if i and (c - times[i - 1]).total_seconds() <= window:
                hits.append(((c - times[i - 1]).total_seconds(), marks[i - 1][1]))
        if len(hits) < min_n:
            continue
        share = _coverage(times, window, start, end)
        expected = share * len(crashes)
        if expected > 0 and len(hits) / expected < min_ratio:
            continue
        cam = ctx.camera_for_log_name(log_name)
        name = cam.name if cam else log_name
        delays = sorted(d for d, _ in hits)
        after_loss = sum(1 for _, k in hits if k == "loss")
        ratio = f"{len(hits) / expected:.0f} times" if expected > 0 else "far"
        yield make(
            "STB-007",
            Severity.MEDIUM,
            f"{len(hits)} of {len(crashes)} Blue Iris crashes in the last {days:.0f} days came "
            f"within {window:g} seconds after {name} lost its stream or reconnected. That is "
            f"{ratio} more than chance would give. This shows timing, not proof, but it "
            "points to Blue Iris failing while it handles this camera's dropouts.",
            evidence=[
                f"The {window:g} seconds after this camera's dropouts and reconnects make up "
                f"{share:.1%} of the time, so by chance about {expected:.1f} crashes would "
                "fall in them",
                f"Delay from the dropout to the crash: median {median(delays):.0f} s, "
                f"from {delays[0]:.0f} to {delays[-1]:.0f} s",
                f"After a stream loss: {after_loss}; after a reconnect: {len(hits) - after_loss}",
                "Reconnects in the first 2 minutes after Blue Iris starts are not counted",
            ],
            fix=[
                "To test it, disable this camera in Blue Iris for a day or two and compare "
                "the number of crashes (STB-001). Turn it back on afterwards.",
                "Report it to Blue Iris support with a crash dump from one of these crashes "
                "(see STB-002 and STB-005), and say the crashes follow this camera's dropouts.",
                "Make the camera drop less often: see the NET-001 and NET-003 findings for it.",
            ],
            subject=name,
        )


ISSUE_LABELS = {
    "hw_decode_failed": "Hardware decoding could not start",
    "decoder_deadlock": "A decoder hung and was abandoned",
    "clip_corrupt": "A recording could not be extended (possibly corrupt)",
    "clip_write_error": "A recording could not be written",
    "clip_unsupported_hw": "Unsupported hardware compression in a recording",
    "out_of_memory": "The camera's stream ran out of memory",
}
RECORDING_ISSUES = {"clip_corrupt", "clip_write_error", "out_of_memory"}


@rule(
    "LOG-001",
    "Blue Iris reported decoder or recording errors",
    CAT,
    thresholds={"medium_recording_errors": 3},
)
def decoder_errors(ctx: Context):
    if not ctx.logs:
        return
    # After a crash, Blue Iris cannot extend the recordings it was writing and logs
    # "possibly corrupt" for each camera as it starts (seen live: all 45 such lines
    # within a minute of a start). Those are an effect of the crash (STB-001).
    starts = sorted(ctx.logs.starts)
    by_obj: dict[str, list] = {}
    for i in recent_items(ctx, ctx.logs.decoder_issues):
        if i.kind == "clip_corrupt" and _after_start(starts, i.time):
            continue
        by_obj.setdefault(i.obj, []).append(i)
    for obj, items in sorted(by_obj.items()):
        cam = ctx.camera_for_log_name(obj)
        name = cam.name if cam else obj
        kinds = {i.kind for i in items}
        fix = []
        if "hw_decode_failed" in kinds:
            fix.append(
                "Hardware decoding failed: update the graphics driver, or turn hardware "
                "decoding off for this camera (camera settings > Video)."
            )
        if "decoder_deadlock" in kinds:
            fix.append(
                "A hung decoder usually means a bad stream or a decoder bug: update Blue "
                "Iris and the graphics driver, and report repeated hangs to Blue Iris support."
            )
        if kinds & {"clip_corrupt", "clip_write_error", "clip_unsupported_hw"}:
            fix.append(
                "Recording errors: check the recording drive's health (STO-003) and free "
                "space, and that antivirus does not scan it (SYS-003)."
            )
        if "out_of_memory" in kinds:
            fix.append(
                "Out of memory: check Blue Iris's memory use and STB-004; sub streams "
                "(CAM-002) reduce it."
            )
        recording = sum(1 for i in items if i.kind in RECORDING_ISSUES)
        medium = recording >= ctx.threshold("LOG-001", "medium_recording_errors")
        yield make(
            "LOG-001",
            Severity.MEDIUM if medium else Severity.LOW,
            f"Blue Iris logged {plural(len(items), 'decoder or recording error')} for "
            f"{name} in the last 30 days.",
            evidence=count_by(items, ISSUE_LABELS) + [span_line(items)],
            fix=fix,
            subject=name,
        )
