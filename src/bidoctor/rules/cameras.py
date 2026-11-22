"""Camera configuration rules."""

from __future__ import annotations

from collections import defaultdict

from bidoctor.rules.engine import Context, Severity, make, rule
from bidoctor.rules.helpers import fmt_rate, recent_losses, window_days

CAT = "Camera setup"

SUB_STREAM_ABOVE_PIXELS = 1920 * 1088  # 1080p, allowing for encoders that pad to 1088


@rule("CAM-001", "Main and sub stream are the same", CAT)
def same_main_and_sub(ctx: Context):
    for c in ctx.bi.cameras if ctx.bi else []:
        if c.enabled and c.same_main_and_sub:
            yield make(
                "CAM-001",
                Severity.MEDIUM,
                f"{c.name} uses {c.main_path} for both the main and the sub stream.",
                evidence=[f"Main stream path: {c.main_path}", f"Sub stream path: {c.sub_path}"],
                fix=[
                    "In Blue Iris, open the camera's settings > Video > Configure.",
                    "Set the main stream to the camera's high-resolution stream and the sub "
                    "stream to its low-resolution stream (for many cameras /stream1 and "
                    "/stream2, or subtype=0 and subtype=1).",
                    "Blue Iris then records the main stream and uses the sub stream for motion "
                    "detection and live view, which also lowers CPU use.",
                ],
                subject=c.name,
            )


@rule("CAM-002", "Camera has no sub stream", CAT)
def no_sub_stream(ctx: Context):
    for c in ctx.bi.cameras if ctx.bi else []:
        res = c.main_resolution
        # The Blue Iris guide recommends a sub stream for cameras over 2 MP. A
        # 1080p camera (sold as "2 MP", 2.07 million pixels) is not reported.
        big = res and res.width * res.height > SUB_STREAM_ABOVE_PIXELS
        if c.enabled and c.ip and not c.has_sub_stream and big:
            yield make(
                "CAM-002",
                Severity.LOW,
                f"{c.name} streams {res} ({res.megapixels} MP) with no sub stream configured.",
                evidence=[f"Main stream: {c.main_path or '(default)'} at {res}"],
                fix=[
                    "Configure the camera's low-resolution stream as the sub stream "
                    "(camera settings > Video > Configure).",
                    "Blue Iris decodes the sub stream for motion and display and keeps "
                    "recording the main stream, which can cut CPU use substantially.",
                ],
                subject=c.name,
            )


@rule(
    "CAM-003",
    "Short watchdog timeout on a camera that drops often",
    CAT,
    thresholds={"short_timeout": 20, "losses_per_day": 3},
)
def short_watchdog(ctx: Context):
    if not ctx.bi or not ctx.logs:
        return
    # Blue Iris can store watchdog settings per profile; use the active profile's.
    profile, live = ctx.active_profile()
    settings = {c.name: c.watchdog_for(profile) for c in ctx.bi.cameras}
    timeouts = [w.timeout for w in settings.values() if w and w.timeout]
    typical = max(set(timeouts), key=timeouts.count) if timeouts else None
    days = window_days(ctx)
    for log_name, sig in ctx.logs.signal.items():
        cam = ctx.camera_for_log_name(log_name)
        wd = settings.get(cam.name) if cam else None
        if not cam or not cam.enabled or not wd or not wd.enabled:
            continue
        t = wd.timeout
        if t is None or t >= ctx.threshold("CAM-003", "short_timeout"):
            continue
        losses = recent_losses(ctx, sig)
        if days <= 0 or len(losses) / days < ctx.threshold("CAM-003", "losses_per_day"):
            continue
        ev = [f"Watchdog timeout: {t} seconds", f"Stream losses: {fmt_rate(len(losses), days)}"]
        if profile in cam.watchdog_profiles:
            which = "active profile" if live else "profile 1 (Blue Iris was not asked)"
            ev.append(f"Setting from the {which}, {profile}")
        if typical and typical != t:
            ev.append(f"Most cameras on this system use {typical} seconds")
        yield make(
            "CAM-003",
            Severity.MEDIUM,
            f"{cam.name} has a short watchdog timeout ({t} seconds) and loses its "
            "stream often. On a slow or lossy link, short delays are then treated as "
            "outages and the camera is reconnected each time.",
            evidence=ev,
            fix=[
                "In the camera's settings > Watchdog, raise the timeout (for example to 30 "
                "seconds) so brief network delays do not force a reconnect.",
                "Then fix the underlying link (see the network findings for this camera).",
            ],
            subject=cam.name,
        )


@rule("CAM-004", "Two cameras use the same address and stream", CAT)
def duplicate_streams(ctx: Context):
    groups: dict[tuple, list[str]] = defaultdict(list)
    for c in ctx.bi.cameras if ctx.bi else []:
        if c.enabled and c.ip:
            groups[(c.ip, c.http_port, c.main_path)].append(c.name)
    for (ip, port, path), names in groups.items():
        if len(names) > 1:
            yield make(
                "CAM-004",
                Severity.MEDIUM,
                f"{', '.join(names)} all connect to {ip} with the same stream.",
                evidence=[f"Address {ip} port {port}, stream {path or '(default)'}"],
                fix=[
                    "Check that each camera entry points at the right device. Duplicates "
                    "double the load on the camera and the network.",
                    "If this is deliberate (a clone), use Blue Iris's clone option so the "
                    "stream is only pulled once.",
                ],
                subject=names[0],
            )
