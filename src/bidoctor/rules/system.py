"""Windows and Blue Iris system configuration rules."""

from __future__ import annotations

from pathlib import Path

from bidoctor.rules.engine import Context, Severity, make, rule
from bidoctor.rules.helpers import plural, sysinfo_section

CAT = "System"

# IP geolocation services return this point for "somewhere in the USA".
US_DEFAULT = (39.83, -98.58)


def km_between(a: tuple[float, float], b: tuple[float, float]) -> float:
    """Great-circle distance in km between two (latitude, longitude) points."""
    import math

    la1, lo1, la2, lo2 = map(math.radians, (*a, *b))
    h = (
        math.sin((la2 - la1) / 2) ** 2
        + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
    )
    return 2 * 6371 * math.asin(min(1.0, math.sqrt(h)))


@rule("SYS-001", "Blue Iris location does not match this PC's time zone", CAT,
      thresholds={"max_km": 50})  # fmt: skip
def location_mismatch(ctx: Context):
    if not ctx.bi or ctx.bi.location.latitude is None or ctx.bi.location.longitude is None:
        return
    lat, lon = ctx.bi.location.latitude, ctx.bi.location.longitude
    tz = sysinfo_section(ctx, "timezone")
    offset = tz.get("utc_offset_minutes") if tz else None
    reasons = []
    if abs(lat - US_DEFAULT[0]) < 0.1 and abs(lon - US_DEFAULT[1]) < 0.1:
        reasons.append("it is the default point used for 'somewhere in the USA'")
    if offset is not None:
        solar = lon * 4  # minutes from UTC for this longitude
        if abs(solar - offset) > 75:
            reasons.append(
                f"longitude {lon:.1f} implies about UTC{solar / 60:+.1f}h but the PC uses "
                f"UTC{offset / 60:+.1f}h"
            )
    mine = ctx.config.location
    if mine is not None and mine.source != "blue-iris":  # what you told bi-doctor's setup
        km = km_between((lat, lon), (mine.latitude, mine.longitude))
        if km > ctx.threshold("SYS-001", "max_km"):
            where = f"ZIP {mine.zip}" if mine.zip else f"{mine.latitude}, {mine.longitude}"
            reasons.append(
                f"it is {km:,.0f} km from the location given in bi-doctor's setup ({where})"
            )
    if not reasons:
        return
    yield make(
        "SYS-001",
        Severity.LOW,
        f"Blue Iris's location ({lat:.2f}, {lon:.2f}) looks wrong: {'; '.join(reasons)}. "
        "Sunrise and sunset schedules and day/night profiles will switch at the wrong time.",
        evidence=[f"Blue Iris latitude {lat}, longitude {lon}"]
        + ([f"Windows time zone {tz.get('id')}"] if tz else []),
        fix=[
            "Set the PC's real latitude and longitude in Blue Iris's settings (used for "
            "sunrise and sunset).",
            "Run 'bidoctor setup' to give bi-doctor the right location for its day/night analysis.",
        ],
    )


@rule("SYS-002", "Windows is allowed to go to sleep", CAT)
def sleep_enabled(ctx: Context):
    power = sysinfo_section(ctx, "power")
    secs = power.get("sleep_after_ac_seconds") if power else None
    if secs:
        yield make(
            "SYS-002",
            Severity.HIGH,
            f"The power plan puts the PC to sleep after {secs // 60} minutes. Blue Iris "
            "stops recording while the PC sleeps.",
            evidence=[f"Power plan: {power.get('scheme_name')}, sleep after {secs} s on AC"],
            fix=["Settings > System > Power: set 'Make my device sleep after' to Never."],
        )


def _covered(path: str, exclusions: list[str]) -> bool:
    p = path.rstrip("\\").lower()
    return any(
        p == e.rstrip("\\").lower() or p.startswith(e.rstrip("\\").lower() + "\\")
        for e in exclusions
    )


@rule("SYS-003", "Antivirus scans Blue Iris folders", CAT)
def defender_exclusions(ctx: Context):
    d = sysinfo_section(ctx, "defender")
    if not ctx.bi or not d:
        return
    paths = [p for p in d.get("exclusion_paths", []) if p and not str(p).startswith("N/A")]
    if any(str(p).startswith("N/A") for p in d.get("exclusion_paths", [])):
        return  # not readable without admin rights
    # The Blue Iris guide asks for the process plus the database and recording
    # folders. The program folder is not on its list.
    wanted = [p for p in [ctx.bi.db_path] + [f.path for f in ctx.bi.storage] if p]
    missing = list(dict.fromkeys(p for p in wanted if not _covered(p, paths)))
    procs = [str(x).lower() for x in d.get("exclusion_processes", [])]
    proc_missing = not any(x.endswith("blueiris.exe") for x in procs)
    if not missing and not proc_missing:
        return
    ev = [f"Not excluded: {p}" for p in missing]
    if proc_missing:
        ev.append("Not excluded: process BlueIris.exe")
    yield make(
        "SYS-003",
        Severity.LOW,
        "Microsoft Defender scans Blue Iris or its database and recording folders. "
        "Scanning every video file as it is written costs CPU and disk time.",
        evidence=ev,
        fix=[
            "Windows Security > Virus & threat protection > Manage settings > Exclusions: "
            "add the folders above and the BlueIris.exe process."
        ],
    )


@rule("SYS-004", "Blue Iris is not saving its log to a file", CAT)
def log_not_saved(ctx: Context):
    if ctx.bi and ctx.bi.log_enabled is False:
        yield make(
            "SYS-004",
            Severity.LOW,
            "Blue Iris's log is not saved to disk, so bi-doctor (and you) cannot look back "
            "at camera dropouts and restarts.",
            evidence=["Status > Log: 'Save to file' is off"],
            fix=["In Blue Iris, open Status > Log and tick 'Save to file'."],
        )


@rule("SYS-005", "Blue Iris 5 is still installed next to Blue Iris 6", CAT)
def bi5_leftovers(ctx: Context):
    """An old Blue Iris 5 service still set to start can stop Blue Iris 6 from starting;
    its folder, firewall rules and tasks cause path mix-ups."""
    if not ctx.bi or not str(ctx.bi.version or "").startswith("6"):
        return
    left = sysinfo_section(ctx, "bi5_leftovers")
    if not isinstance(left, dict):
        return
    services = [s for s in left.get("services") or [] if isinstance(s, dict)]
    active = [
        s for s in services if str(s.get("start")) == "Auto" or str(s.get("state")) == "Running"
    ]
    items = []
    if left.get("folders"):
        items += [f"Folder: {f}" for f in left["folders"]]
    items += [
        f"Service {s.get('name')}: {s.get('state')}, start {s.get('start')}" for s in services
    ]
    for key, label in (("firewall_rules", "firewall rule"), ("tasks", "scheduled task"),
                       ("startup", "startup entry")):  # fmt: skip
        n = int(left.get(key) or 0)
        if n:
            items.append(f"{plural(n, label)} pointing into Blue Iris 5")
    if not items:
        return
    yield make(
        "SYS-005",
        Severity.MEDIUM if active else Severity.LOW,
        "Parts of Blue Iris 5 are still on this PC next to Blue Iris 6"
        + (
            ", including a service that starts with Windows: it can stop Blue Iris 6 from starting."
            if active
            else "."
        ),  # fmt: skip
        evidence=items,
        fix=[
            "Export Blue Iris 6's settings first (Settings > About > Export).",
            "Uninstall Blue Iris 5 from Settings > Apps if it is listed; otherwise stop and "
            "disable its service, delete its firewall rules and tasks, and then its folder.",
        ],
    )


@rule("SYS-006", "Blue Iris does not run as a Windows service", CAT)
def not_a_service(ctx: Context):
    """As a service Blue Iris starts with Windows, before anyone signs in, and Windows can
    restart it after a crash."""
    if not ctx.bi:
        return
    svc = sysinfo_section(ctx, "service")
    # The section ran and found no service for BlueIris.exe (None), or it is missing or
    # failed (absent, or an error object): only the first says anything.
    no_service = "service" in ctx.sysinfo and ctx.sysinfo["service"] is None
    program = ctx.bi.runs_as_service is False or (no_service and ctx.bi.runs_as_service is not True)
    if not program and not isinstance(svc, dict):
        return  # cannot tell
    from bidoctor.rules.stability import _recent_crashes

    crashes = len(_recent_crashes(ctx))
    crashed = f"Blue Iris crashed {plural(crashes, 'time')} in the last 30 days." if crashes else ""
    if program:
        yield make(
            "SYS-006",
            Severity.MEDIUM if crashes else Severity.LOW,
            "Blue Iris runs as a program, not a Windows service: it does not start until "
            "someone signs in, stops when they sign out, and nothing restarts it after a "
            f"crash. {crashed}".strip(),
            evidence=[
                "Blue Iris setting: run as a service is off"
                if ctx.bi.runs_as_service is False
                else "No Windows service runs BlueIris.exe"
            ]
            + ([crashed] if crashed else []),
            fix=[
                "In Blue Iris, Settings > Startup: tick 'Run as a Windows service'. Give the "
                "service a named Windows account (not LocalSystem) if Blue Iris records to a "
                "network share.",
                "Then in services.msc > Blue Iris > Recovery, set 'Restart the Service' for "
                "the first and second failures.",
            ],
        )
        return
    problems = []
    if str(svc.get("start")) not in ("Auto", "Automatic"):
        problems.append(f"The service starts {str(svc.get('start')).lower()}, not automatically")
    if crashes and svc.get("restarts") is False:
        problems.append("Windows is not set to restart the service after a failure")
    if not problems:
        return
    yield make(
        "SYS-006",
        Severity.MEDIUM if crashes else Severity.LOW,
        "The Blue Iris service is not set up to keep running: "
        + "; ".join(problems).lower()
        + (f". {crashed}" if crashed else "."),
        evidence=problems + [f"Service state: {svc.get('state')}"],
        fix=[
            "In services.msc > Blue Iris: Startup type Automatic; on the Recovery tab, "
            "'Restart the Service' for the first and second failures.",
        ],
        subject="service settings",
        title="The Blue Iris service is not set to start or restart by itself",
    )


@rule(
    "SYS-007",
    "The bi-doctor monitor is not recording",
    CAT,
    thresholds={"silent_minutes": 30, "failing_hours": 1},
)
def monitor_not_recording(ctx: Context):
    """The monitor watching itself: nothing recorded for a while, or a source (pings, the
    web API, the log...) failing for an hour or more. Without it the dashboard and the
    checks that use its history go stale without saying so."""
    import time

    from bidoctor.monitor.runtime import read_heartbeat

    store = ctx.store
    if store is None:
        return
    now = ctx.current_time().timestamp()
    latest = store.latest_sample_ts()
    if latest and now - latest >= ctx.threshold("SYS-007", "silent_minutes") * 60:
        from datetime import datetime

        from bidoctor.core import timefmt

        yield make(
            "SYS-007",
            Severity.HIGH,
            "The bi-doctor monitor has recorded nothing since "
            f"{timefmt.stamp(datetime.fromtimestamp(latest))}: the dashboard and the "
            "checks that use its history are out of date.",
            evidence=[f"Newest data: {(now - latest) / 3600:.1f} hours old"],
            fix=[
                "Check the monitor: bidoctor monitor status (an administrator window).",
                "Restart Windows, or run 'bidoctor monitor uninstall' then 'bidoctor monitor "
                "install'. The recorded data is kept.",
            ],
            subject="recording",
            title="The bi-doctor monitor stopped recording",
        )
        return
    hb = read_heartbeat(getattr(store, "path", Path(".")).parent) or {}
    hours = ctx.threshold("SYS-007", "failing_hours")
    for name, st in sorted((hb.get("collectors") or {}).items()):
        if not isinstance(st, dict) or int(st.get("failures_in_a_row") or 0) < 3:
            continue
        since = float(st.get("last_ok") or hb.get("started") or time.time())
        if now - since < hours * 3600:
            continue
        yield make(
            "SYS-007",
            Severity.MEDIUM,
            f"The monitor's {name} source has been failing for {(now - since) / 3600:.0f} "
            "hours, so what it measures is missing from the dashboard and the checks.",
            evidence=[
                f"Last error: {str(st.get('last_error') or '?')[:200]}",
                f"Failures in a row: {st.get('failures_in_a_row')}",
            ],  # fmt: skip
            fix=[
                "bidoctor monitor status shows each source. For the web API: check the Blue "
                "Iris user with Set Blue Iris user; for pings: check the camera addresses.",
            ],
            subject=f"source {name}",
        )
