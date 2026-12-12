"""Recording storage rules."""

from __future__ import annotations

from collections import defaultdict
from datetime import timedelta

from bidoctor.rules.engine import Context, Severity, make, rule
from bidoctor.rules.helpers import (
    count_by,
    drive_of,
    plural,
    recent_items,
    span_line,
    sysinfo_section,
)

CAT = "Storage"


def _volumes(ctx: Context) -> dict[str, dict]:
    vols = sysinfo_section(ctx, "volumes") or []
    return {str(v.get("drive", "")).upper(): v for v in vols if v.get("drive")}


@rule("STO-001", "Storage limits are larger than the drive", CAT, thresholds={"warn_pct": 95})
def caps_exceed_drive(ctx: Context):
    if not ctx.bi:
        return
    vols = _volumes(ctx)
    caps: dict[str, list] = defaultdict(list)
    for f in ctx.bi.storage:
        d = drive_of(f.path)
        if d and f.limit_by_size and f.size_limit_gb:
            caps[d].append(f)
    for d, folders in caps.items():
        vol = vols.get(d)
        if not vol or not vol.get("size_gb"):
            continue
        total = sum(f.size_limit_gb for f in folders)
        size = vol["size_gb"]
        if total <= size * ctx.threshold("STO-001", "warn_pct") / 100:
            continue
        over = total > size
        yield make(
            "STO-001",
            Severity.HIGH if over else Severity.LOW,
            (
                f"The size limits of the folders on drive {d} add up to {total:g} GB, but the "
                f"drive holds {size:g} GB. Blue Iris will run out of space before it starts "
                "deleting old recordings."
            )
            if over
            else (
                f"The size limits of the folders on drive {d} add up to {total:g} GB of the "
                f"drive's {size:g} GB ({total / size:.0%}), leaving little free space once "
                "the folders fill up."
            ),
            evidence=[f"{f.name}: {f.size_limit_gb:g} GB ({f.path})" for f in folders],
            fix=[
                "Lower the limits in Settings > Storage so they add up to about 90% of the "
                "drive, leaving room for the database and other files."
            ],
            subject=d,
            title=None if over else "Storage limits leave little free space",
        )


@rule("STO-002", "Recordings are on the Windows drive", CAT, thresholds={"full_pct": 85})
def on_system_drive(ctx: Context):
    if not ctx.bi:
        return
    system = str(ctx.sysinfo.get("system_drive") or "C:").upper()
    vol = _volumes(ctx).get(system) or {}
    size, free = vol.get("size_gb"), vol.get("free_gb")
    full = (1 - free / size) * 100 if size and free is not None else None
    limit = ctx.threshold("STO-002", "full_pct")
    for f in ctx.bi.storage:
        if f.index == 0 and drive_of(f.path) == system:
            # Info since 0.5: a common, workable setup. Low once the drive fills up.
            busy = full is not None and full >= limit
            yield make(
                "STO-002",
                Severity.LOW if busy else Severity.INFO,
                f"New recordings are written to {f.path}, on the same drive as Windows. "
                "Constant video writing wears the system drive and a full drive can stop "
                "Windows and Blue Iris." + (f" The drive is {full:.0f}% full." if busy else ""),
                evidence=[f"Folder {f.name}: {f.path}"]
                + (
                    [f"Drive {system}: {free:g} GB free of {size:g} GB"] if full is not None else []
                ),
                fix=[
                    "Move the New folder to a separate drive (ideally a surveillance-rated "
                    "hard disk) in Settings > Storage."
                ],
                subject=f.name,
            )


@rule("STO-003", "A disk reports a health problem", CAT)
def disk_health(ctx: Context):
    for d in sysinfo_section(ctx, "physical_disks") or []:
        health = str(d.get("health", ""))
        if health and health.lower() not in ("healthy", "0"):
            yield make(
                "STO-003",
                Severity.HIGH,
                f"Windows reports the disk {d.get('name')} as '{health}'.",
                evidence=[f"{d.get('name')}: {d.get('media')} {d.get('size_gb')} GB, {health}"],
                fix=["Back up recordings you need and replace the disk."],
                subject=str(d.get("name")),
            )


@rule("STO-004", "Recording drive is almost full with no size limit", CAT)
def nearly_full(ctx: Context):
    if not ctx.bi:
        return
    vols = _volumes(ctx)
    limited = {drive_of(f.path) for f in ctx.bi.storage if f.limit_by_size}
    for d in {drive_of(f.path) for f in ctx.bi.storage if f.path}:
        vol = vols.get(d or "")
        if not vol or not vol.get("size_gb") or d in limited:
            continue
        free_pct = 100 * vol.get("free_gb", 0) / vol["size_gb"]
        if free_pct < 5:
            yield make(
                "STO-004",
                Severity.HIGH,
                f"Drive {d} has {vol.get('free_gb')} GB free ({free_pct:.0f}%) and no Blue "
                "Iris folder on it has a size limit.",
                evidence=[f"Drive {d}: {vol.get('free_gb')} of {vol['size_gb']} GB free"],
                fix=["Set a size limit on the folders on this drive in Settings > Storage."],
                subject=d,
            )


DB_LABELS = {
    "add_failed": "A clip could not be added to the database (AddToBIDB failed)",
    "live_sem_stuck": "The database lock was stuck (live.sem stuck)",
    "no_exclusive_access": "A database repair could not get exclusive access",
}


@rule("DB-001", "Blue Iris could not write to its database", CAT)
def database_errors(ctx: Context):
    if not ctx.logs or not ctx.logs.last:
        return
    items = recent_items(ctx, ctx.logs.db_issues)
    if not items:
        return
    ongoing = ctx.logs.last - items[-1].time <= timedelta(days=1)
    ev = count_by(items, DB_LABELS) + [span_line(items)]
    if not ongoing:
        ev.append(f"Not seen in the last {(ctx.logs.last - items[-1].time).days} days")
    if ctx.bi and ctx.bi.db_path:
        ev.append(f"Database folder: {ctx.bi.db_path}")
    yield make(
        "DB-001",
        Severity.HIGH if ongoing else Severity.MEDIUM,
        f"Blue Iris logged {plural(len(items), 'database error')} in the last 30 days"
        + (", and they are still happening. " if ongoing else ". ")
        + "Clips that are not in the database do not show in the clip list or on the "
        "timeline, although the files may still be on disk.",
        evidence=ev,
        fix=[
            "Check that the database folder's drive has free space and that antivirus does "
            "not scan the folder (SYS-003).",
            "Use Blue Iris's own database repair (it rebuilds the clip list from the "
            "files) at a quiet time; recording can pause while it runs.",
            "If the errors continue, send these log lines to Blue Iris support.",
        ],
    )
