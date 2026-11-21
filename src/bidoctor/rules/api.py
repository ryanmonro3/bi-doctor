"""Rules that use Blue Iris's own live view of the cameras (needs saved API credentials)."""

from __future__ import annotations

from bidoctor.rules.engine import Context, Severity, make, rule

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


@rule("API-002", "Camera frame rate is well below its setting", CAT)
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
        if live.fps >= 0.6 * cam.expected_fps:
            continue
        yield make(
            "API-002",
            Severity.MEDIUM,
            f"{cam.name} delivers {live.fps:g} frames per second, but Blue Iris expects "
            f"{cam.expected_fps:g}. Missing frames usually mean a weak network link or a "
            "camera that cannot keep up with its own settings.",
            evidence=[
                f"Live frame rate {live.fps:g} fps (Blue Iris API)",
                f"Expected {cam.expected_fps:g} fps (camera settings)",
            ],
            fix=[
                "Match the frame rate set in the camera's own web page to the one in Blue "
                "Iris, and lower the bitrate if the camera is on Wi-Fi.",
            ],
            subject=cam.name,
        )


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
