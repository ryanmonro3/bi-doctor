"""Rules that use Blue Iris's own live view of the cameras (needs saved API credentials)."""

from __future__ import annotations

from bidoctor.rules.engine import Context, Severity, make, rule
from bidoctor.rules.helpers import per_day, recent_losses, window_days

CAT = "Live status"


@rule("API-001", "Camera has no signal right now", CAT)
def no_signal_now(ctx: Context):
    snap = ctx.api
    if not snap or not snap.ok:
        return
    for c in snap.cameras:
        if not c.enabled or c.paused:
            continue
        if c.no_signal or c.online is False:
            yield make(
                "API-001",
                Severity.HIGH,
                f"Blue Iris reports that {c.display_name} has no video right now.",
                evidence=[
                    f"isNoSignal={c.no_signal}, isOnline={c.online}",
                    *([f"Blue Iris error: {c.error}"] if c.error else []),
                ],
                fix=[
                    "Open the camera in Blue Iris and check its status; check power and "
                    "network for the camera.",
                ],
                subject=c.display_name,
            )


@rule("API-002", "Camera is losing frames", CAT)
def low_fps(ctx: Context):
    snap = ctx.api
    if not snap or not snap.ok or not ctx.bi:
        return
    for cam in ctx.bi.cameras:
        live = snap.camera(cam.short_name)
        if not cam.enabled or not live or live.paused or live.no_signal:
            continue
        if not cam.expected_fps or cam.expected_fps < 5 or live.fps is None:
            continue
        ratio = live.fps / cam.expected_fps
        if ratio >= 0.6:
            continue
        evidence = [
            f"Live frame rate {live.fps:g} fps (Blue Iris API)",
            f"Blue Iris setting {cam.expected_fps:g} fps",
        ]
        if _link_trouble(ctx, cam, live):
            yield make(
                "API-002",
                Severity.MEDIUM,
                f"{cam.name} delivers {live.fps:g} frames per second, but Blue Iris is set "
                f"for {cam.expected_fps:g}, and the camera's link is unstable. Frames are "
                "probably being lost on the way.",
                evidence=evidence + _trouble_evidence(ctx, cam, live),
                fix=[
                    "Improve the camera's network link (Wi-Fi signal, cable, switch port).",
                    "Lower the camera's bitrate or frame rate in its own web page, then set "
                    "the same frame rate in Blue Iris.",
                ],
                subject=cam.name,
            )
        else:
            yield make(
                "API-002",
                Severity.LOW,
                f"{cam.name} delivers a steady {live.fps:g} frames per second, but Blue Iris "
                f"is set for {cam.expected_fps:g}. The link looks healthy, so the camera is "
                "most likely configured for a lower frame rate than Blue Iris expects.",
                evidence=evidence + ["No sign of an unstable link"],
                fix=[
                    "Set the same frame rate in the camera's own web page and in Blue Iris "
                    "(camera settings, Video tab). A mismatch can upset motion detection "
                    "timing and the recorded frame rate.",
                ],
                subject=cam.name,
                title="Camera frame rate does not match its Blue Iris setting",
            )


def _probe_for(ctx: Context, cam):
    return next((p for p in ctx.probes if p.name == cam.name), None)


def _recent_loss_rate(ctx: Context, cam) -> float:
    if not ctx.logs:
        return 0.0
    sig = ctx.logs.signal.get(cam.short_name) or ctx.logs.signal.get(cam.name)
    if not sig:
        return 0.0
    return per_day(len(recent_losses(ctx, sig)), window_days(ctx))


def _link_trouble(ctx: Context, cam, live) -> bool:
    """Signs that frames are being lost rather than never sent."""
    if (live.no_signal_count or 0) > 0:
        return True
    p = _probe_for(ctx, cam)
    if p and p.sent and (p.loss_pct >= 5 or (p.percentile(95) or 0) >= 300):
        return True
    return _recent_loss_rate(ctx, cam) >= 5


def _trouble_evidence(ctx: Context, cam, live) -> list[str]:
    out = []
    if live.no_signal_count:
        out.append(f"No-signal events since Blue Iris started: {live.no_signal_count}")
    p = _probe_for(ctx, cam)
    if p and p.sent:
        out.append(
            f"Ping test: {p.loss_pct:.0f}% loss, 95th percentile {p.percentile(95) or 0:.0f} ms"
        )
    rate = _recent_loss_rate(ctx, cam)
    if rate >= 1:
        out.append(f"Stream losses: {rate:.0f} per day (Blue Iris log)")
    return out


@rule("API-003", "bi-doctor is using a Blue Iris administrator account", CAT)
def admin_account(ctx: Context):
    snap = ctx.api
    if snap and snap.ok and snap.admin:
        yield make(
            "API-003",
            Severity.LOW,
            "The Blue Iris user saved in bi-doctor has administrator rights. bi-doctor only "
            "needs to view cameras, and its password is stored on this PC.",
            evidence=["Blue Iris login answered admin=true"],
            fix=[
                "In Blue Iris, Settings > Users, add a user without administrator rights, "
                "then run 'bidoctor set-credentials' with that user.",
            ],
        )


@rule("API-004", "bi-doctor could not use the Blue Iris web API", CAT)
def api_unavailable(ctx: Context):
    snap = ctx.api
    if snap and not snap.ok:
        yield make(
            "API-004",
            Severity.LOW,
            "The live checks were skipped because bi-doctor could not log in to Blue Iris.",
            evidence=[snap.error or "unknown error"],
            fix=[
                "Check that the Blue Iris web server is on (Settings > Web server).",
                "Run 'bidoctor set-credentials' to enter the user name and password again.",
            ],
        )
