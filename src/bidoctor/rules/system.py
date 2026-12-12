"""Windows and Blue Iris system configuration rules."""

from __future__ import annotations

from bidoctor.rules.engine import Context, Severity, make, rule
from bidoctor.rules.helpers import sysinfo_section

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
