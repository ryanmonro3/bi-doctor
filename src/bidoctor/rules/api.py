"""Rules that use Blue Iris's own live view of the cameras (needs saved API credentials)."""

from __future__ import annotations

from bidoctor.rules.engine import Context, Severity, make, rule
from bidoctor.rules.helpers import per_day, recent_losses, window_days
from bidoctor.rules.network import poor_link

CAT = "Live status"


@rule("API-001", "Camera has no signal right now", CAT)
def no_signal_now(ctx: Context):
    snap = ctx.api
    if not snap or not snap.ok or not snap.cameras_ok:
        return  # not observed (see coverage), which is not the same as healthy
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


@rule("API-002", "Camera is losing frames", CAT, thresholds={"fps_pct": 60, "min_max_fps": 5})
def low_fps(ctx: Context):
    snap = ctx.api
    if not snap or not snap.ok or not snap.cameras_ok or not ctx.bi:
        return
    pct = ctx.threshold("API-002", "fps_pct")
    floor = ctx.threshold("API-002", "min_max_fps")
    for cam in ctx.bi.cameras:
        live = snap.camera(cam.short_name)
        if not cam.enabled or not live or live.paused or live.no_signal:
            continue
        if not cam.expected_fps or cam.expected_fps < floor or live.fps is None:
            continue
        if live.fps / cam.expected_fps * 100 >= pct:
            continue
        # For a network camera, expected_fps is Blue Iris's "max frame rate": the
        # highest rate it has seen from the camera. Blue Iris raises it by itself but
        # never lowers it, so it is a reference point, not a setting.
        evidence = [
            f"Live frame rate {live.fps:g} fps (Blue Iris API)",
            f"Blue Iris max frame rate {cam.expected_fps:g} fps (the highest rate it "
            "has seen from this camera)",
        ]
        if _link_trouble(ctx, cam, live):
            yield make(
                "API-002",
                Severity.MEDIUM,
                f"{cam.name} delivers {live.fps:g} frames per second, well below the "
                f"{cam.expected_fps:g} Blue Iris has seen from it, and the camera's link is "
                "unstable right now. Frames are probably being lost on the way.",
                evidence=evidence + _trouble_evidence(ctx, cam, live) + _history_note(ctx, cam),
                fix=[
                    "Improve the camera's network link (Wi-Fi signal, cable, switch port).",
                    "Lower the camera's bitrate or frame rate in its own web page.",
                ],
                subject=cam.name,
            )
        else:
            yield make(
                "API-002",
                Severity.LOW,
                f"{cam.name} delivers a steady {live.fps:g} frames per second, but Blue Iris "
                f"has seen up to {cam.expected_fps:g} from it. The link is fine right now, so "
                "the camera is most likely set to a lower frame rate than it used to send.",
                evidence=evidence + [_live_ok_line(ctx, cam, live)] + _history_note(ctx, cam),
                fix=[
                    "If you lowered the camera's frame rate on purpose, recording is fine. "
                    "Blue Iris never lowers its max frame rate by itself; set it to the "
                    "camera's rate in camera settings > Video to clear this finding.",
                    "If you did not, check the frame rate in the camera's own web page.",
                ],
                subject=cam.name,
                title="Camera sends fewer frames than Blue Iris has seen from it",
            )


def _probe_for(ctx: Context, cam):
    return next((p for p in ctx.probes if p.name == cam.name), None)


def _live_ok_line(ctx: Context, cam, live) -> str:
    p = _probe_for(ctx, cam)
    parts = []
    if p and p.sent:
        p95 = p.percentile(95) or 0
        parts.append(f"ping test {p.loss_pct:.0f}% loss, 95th percentile {p95:.0f} ms")
    else:
        parts.append("no network test in this scan")
    line = "Link now: " + "; ".join(parts)
    if live.no_signal_count:
        line += (
            f". Blue Iris counted {live.no_signal_count} no-signal events since it started; "
            "those are dropouts, not lost frames"
        )
    return line


def _recent_loss_rate(ctx: Context, cam) -> float:
    if not ctx.logs:
        return 0.0
    sig = ctx.logs.signal.get(cam.short_name) or ctx.logs.signal.get(cam.name)
    if not sig:
        return 0.0
    return per_day(len(recent_losses(ctx, sig)), window_days(ctx))


def _link_trouble(ctx: Context, cam, live) -> bool:
    """Live signs that frames are being lost right now, rather than never sent.

    Only the scan's own ping test counts. Two things are deliberately not used:
    the 30-day log history, and Blue Iris's no-signal count since it started
    (``nNoSignal``). Both count dropouts, where the stream stops and Blue Iris
    reconnects. NET-001 already reports those. A camera that drops for 30 seconds
    every hour but otherwise sends a steady 15 fps is not losing frames.
    (Seen live: such a camera was reported as "losing frames" because of its
    nNoSignal count.)
    """
    p = _probe_for(ctx, cam)
    return bool(p and p.sent and poor_link(ctx, p.loss_pct, p.percentile(95) or 0))


def _trouble_evidence(ctx: Context, cam, live) -> list[str]:
    out = []
    p = _probe_for(ctx, cam)
    if p and p.sent:
        out.append(
            f"Ping test: {p.loss_pct:.0f}% loss, 95th percentile {p.percentile(95) or 0:.0f} ms"
        )
    return out


def _history_note(ctx: Context, cam) -> list[str]:
    """Context only: past stream losses do not decide which form of API-002 applies."""
    rate = _recent_loss_rate(ctx, cam)
    if rate < 1:
        return []
    see = " (see NET-001)" if rate >= ctx.threshold("NET-001", "losses_per_day") else ""
    return [f"Also lost its stream {rate:.0f} times a day over the last 30 days{see}"]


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
