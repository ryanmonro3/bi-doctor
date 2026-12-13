"""Rules that use Blue Iris's own live view of the cameras (needs saved API credentials)."""

from __future__ import annotations

from bisect import bisect_right
from dataclasses import dataclass

from bidoctor.monitor.summary import percentile
from bidoctor.rules.engine import Context, Severity, make, rule
from bidoctor.rules.helpers import per_day, plural, recent_losses, window_days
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


# The camera's usual frame rate comes from the monitor's per-minute history: the 90th
# percentile over the last USUAL_DAYS, from at least USUAL_MIN_MINUTES of data (the 90th
# percentile ignores slower hours, such as at night). After a deliberate change of the
# camera's rate, the new rate becomes usual within about USUAL_DAYS.
# "Now" is the median of the last NOW_MINUTES, from at least NOW_MIN_SAMPLES minutes,
# when the camera's history is recent (the monitor is running); otherwise the live value.
USUAL_DAYS = 3
USUAL_MIN_MINUTES = 360
NOW_MINUTES = 15
NOW_MIN_SAMPLES = 5
RECENT_S = 30 * 60


@dataclass
class FpsHistory:
    usual: float  # what the camera normally sends
    now: float | None  # median of the last minutes, None when the history is not recent
    minutes: int
    recent: bool = True  # the camera's history reaches the last RECENT_S


def fps_history(ctx: Context, cam) -> FpsHistory | None:
    """The camera's usual frame rate from the monitor's store (read-only), or None."""
    store = ctx.store
    if store is None:
        return None
    latest = store.latest_sample_ts()
    if not latest:
        return None
    rows = store.samples(
        "fps", f"camera:{cam.short_name.lower()}", since=latest - USUAL_DAYS * 86400,
        until=latest + 60, source="api",
    )  # fmt: skip
    vals = [(s.ts, s.value) for s in rows if s.value is not None]
    if len(vals) < USUAL_MIN_MINUTES:
        return None
    usual = percentile([v for _, v in vals], 90) or 0.0
    last = vals[-1][0]  # this camera's newest sample, not the store's
    fresh = ctx.current_time().timestamp() - last <= RECENT_S
    recent = sorted(v for ts, v in vals if ts > last - NOW_MINUTES * 60)
    enough = len(recent) >= NOW_MIN_SAMPLES
    now = recent[len(recent) // 2] if fresh and enough else None
    return FpsHistory(usual, now, len(vals), recent=fresh)


@rule("API-002", "Camera is losing frames", CAT, thresholds={"fps_pct": 60, "min_max_fps": 5})
def low_fps(ctx: Context):
    snap = ctx.api
    if not snap or not snap.ok or not snap.cameras_ok or not ctx.bi:
        return
    pct = ctx.threshold("API-002", "fps_pct")
    floor = ctx.threshold("API-002", "min_max_fps")
    for cam in ctx.bi.cameras:
        live = snap.camera(cam.short_name)
        if not cam.enabled or not live or live.paused or live.no_signal or live.fps is None:
            continue
        hist = fps_history(ctx, cam)
        if hist:
            yield from _against_usual(ctx, cam, live, hist, pct, floor)
        else:
            yield from _against_max(ctx, cam, live, pct, floor)


def _fps(v: float) -> str:
    return f"{round(v, 1):g}"


def _max_line(cam) -> str:
    return (
        f"Blue Iris max frame rate {cam.expected_fps:g} fps (the highest rate it has seen "
        "from this camera; it never lowers it by itself)"
    )


def _against_usual(ctx: Context, cam, live, hist: FpsHistory, pct, floor):
    """With the monitor's history: compare with what this camera usually sends. A camera
    set to 15 fps that steadily sends 15 is fine, whatever Blue Iris's max frame rate."""
    if hist.usual < floor:
        return
    if hist.recent and hist.now is None:
        return  # the monitor is running but has too few recent minutes to judge (a restart)
    now = hist.now if hist.now is not None else live.fps
    if now / hist.usual * 100 >= pct:
        return
    how = f"median of the last {NOW_MINUTES} minutes" if hist.now is not None else "live"
    evidence = [
        f"Frame rate now {_fps(now)} fps ({how}), usually {_fps(hist.usual)} fps (90th percentile "
        f"of {hist.minutes / 60:.0f} hours of monitor data over the last {USUAL_DAYS} days)",
    ]
    if cam.expected_fps:
        evidence.append(_max_line(cam))
    if _link_trouble(ctx, cam, live):
        yield make(
            "API-002",
            Severity.MEDIUM,
            f"{cam.name} delivers {_fps(now)} frames per second, well below the "
            f"{_fps(hist.usual)} it usually sends, and the camera's link is unstable right now. "
            "Frames are probably being lost on the way.",
            evidence=evidence + _trouble_evidence(ctx, cam, live) + _history_note(ctx, cam),
            fix=LOSING_FIX,
            subject=cam.name,
        )
    else:
        yield make(
            "API-002",
            Severity.LOW,
            f"{cam.name} delivers {_fps(now)} frames per second, below the {_fps(hist.usual)} it "
            "usually sends, while its link looks fine. Something changed at the camera: its "
            "frame rate setting, its light (many cameras slow down in the dark), or its load.",
            evidence=evidence + [_live_ok_line(ctx, cam, live)] + _history_note(ctx, cam),
            fix=[
                "If you lowered the camera's frame rate on purpose, recording is fine; the "
                f"finding clears by itself about {USUAL_DAYS} days later, once the lower rate is "
                "what the camera usually sends.",
                "If you did not, check the frame rate and exposure settings in the camera's own "
                "web page; a long shutter time at night lowers the frame rate.",
            ],
            subject=cam.name,
            title="Camera sends fewer frames than usual",
        )


def _against_max(ctx: Context, cam, live, pct, floor):
    """No history (the monitor is not installed): Blue Iris's max frame rate is the only
    reference, and it can be higher than the camera is set to send. So only a low rate
    together with a poor link right now is reported."""
    if not cam.expected_fps or cam.expected_fps < floor:
        return
    if live.fps / cam.expected_fps * 100 >= pct or not _link_trouble(ctx, cam, live):
        return
    yield make(
        "API-002",
        Severity.MEDIUM,
        f"{cam.name} delivers {_fps(live.fps)} frames per second, well below the "
        f"{cam.expected_fps:g} Blue Iris has seen from it, and the camera's link is unstable "
        "right now. Frames are probably being lost on the way.",
        evidence=[
            f"Live frame rate {_fps(live.fps)} fps (Blue Iris API)",
            _max_line(cam),
            "No frame-rate history (the monitor is not installed): the max frame rate may be "
            "higher than the camera is set to send",
        ]
        + _trouble_evidence(ctx, cam, live)
        + _history_note(ctx, cam),
        fix=LOSING_FIX,
        subject=cam.name,
    )


LOSING_FIX = [
    "Improve the camera's network link (Wi-Fi signal, cable, switch port).",
    "Lower the camera's bitrate or frame rate in its own web page.",
]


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


@rule("API-004", "Blue Iris refuses the saved login", CAT)
def api_unavailable(ctx: Context):
    # Only a saved login that Blue Iris refuses: a setting to fix. A web server that did not
    # answer is the "Not checked" reason on the live checks instead (since 0.5).
    snap = ctx.api
    if snap and not snap.ok and snap.login_failed:
        yield make(
            "API-004",
            Severity.LOW,
            "Blue Iris refuses the saved login, so the live checks (no signal, frame "
            "rates) are not run.",
            evidence=[snap.error or "login refused"],
            fix=[
                "Run 'bidoctor set-credentials' (Start menu > bi-doctor > Set Blue Iris user) "
                "and enter the limited Blue Iris user's name and password again. That also "
                "allows a new try at once.",
                "Check that the user still exists in Blue Iris (Settings > Users).",
            ],
        )


@rule("API-005", "Blue Iris's web server stopped answering", CAT, thresholds={"min_minutes": 5})
def web_server_outages(ctx: Context):
    """The monitor could not reach Blue Iris's web server for minutes at a time while Blue
    Iris was running: remote viewing, UI3 and apps stop, although recording may go on."""
    store = ctx.store
    if store is None:
        return
    now = int(ctx.current_time().timestamp())
    since = now - 7 * 86400
    marks = sorted(
        [(e.ts, "down") for e in store.events("web_unreachable", since=since, until=now + 60)]
        + [(e.ts, "up") for e in store.events("web_back", since=since, until=now + 60)]
    )
    running = {
        s.ts // 60 * 60
        for s in store.samples("cpu_pct", "process:blueiris", since, now + 60, source="perf")
    }
    # Minutes in which Blue Iris answered the monitor. An outage ends at the first of them
    # after it started, even when its "back" event is missing (the monitor restarted
    # during the outage and forgot it); a later outage then starts on its own.
    answered = store.sample_minutes(since, now + 60, source="api")

    def first_answer(after: int) -> int | None:
        i = bisect_right(answered, after // 60 * 60)
        return answered[i] if i < len(answered) else None

    stretches, start, ongoing = [], None, None
    for ts, what in marks:
        if start is not None:
            ans = first_answer(start)
            if ans is not None and ans <= ts:
                stretches.append((start, ans))
                start = None
            elif what == "up":
                stretches.append((start, ts))
                start = None
                continue
        if what == "down" and start is None:
            start = ts
    if start is not None:
        ans = first_answer(start)
        stretches.append((start, ans if ans is not None else now))
        ongoing = start if ans is None else None

    def bi_ran(a: int, b: int) -> bool:
        minutes = range(a // 60 * 60, b, 60)
        return sum(1 for m in minutes if m in running) >= 0.5 * max(len(minutes), 1)

    min_s = ctx.threshold("API-005", "min_minutes") * 60
    real = [(a, b) for a, b in stretches if b - a >= min_s and bi_ran(a, b)]
    if not real:
        return
    from datetime import datetime

    from bidoctor.core import timefmt

    longest = max(b - a for a, b in real)
    now_down = ongoing is not None and real[-1][0] == ongoing
    yield make(
        "API-005",
        Severity.HIGH if now_down and now - ongoing >= 1800 else Severity.MEDIUM,
        f"Blue Iris's web server stopped answering {plural(len(real), 'time')} in the last 7 "
        "days while Blue Iris kept running"
        + (", and it is not answering now." if now_down else ".")
        + " Remote viewing, UI3 and apps stop while it is down.",
        evidence=[
            f"Longest: {longest / 60:.0f} minutes; in total {sum(b - a for a, b in real) / 60:.0f}",
            "Last: " + timefmt.stamp(datetime.fromtimestamp(real[-1][0], ctx.tz)),
            "From the monitor's polls of Blue Iris's web server",
        ],
        fix=[
            "Check Blue Iris's log for the web server (Status > Log) and whether it banned "
            "an address (SEC-007).",
            "Note the times and compare them with the dashboard's timeline: an update, a "
            "restart or high memory at the same moment points at the cause.",
            "If it keeps happening on one Blue Iris version, tell Blue Iris support.",
        ],
    )
