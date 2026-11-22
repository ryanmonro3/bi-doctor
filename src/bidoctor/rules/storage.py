"""Recording storage rules."""

from __future__ import annotations

from collections import defaultdict

from bidoctor.rules.engine import Context, Severity, make, rule
from bidoctor.rules.helpers import drive_of, sysinfo_section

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


@rule("STO-002", "Recordings are on the Windows drive", CAT)
def on_system_drive(ctx: Context):
    if not ctx.bi:
        return
    system = str(ctx.sysinfo.get("system_drive") or "C:").upper()
    for f in ctx.bi.storage:
        if f.index == 0 and drive_of(f.path) == system:
            yield make(
                "STO-002",
                Severity.LOW,
                f"New recordings are written to {f.path}, on the same drive as Windows. "
                "Constant video writing wears the system drive and a full drive can stop "
                "Windows and Blue Iris.",
                evidence=[f"Folder {f.name}: {f.path}"],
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
