"""Network and camera-link rules (from Blue Iris log history and the scan ping test)."""

from __future__ import annotations

from datetime import timedelta, timezone

from bidoctor.core import sun
from bidoctor.rules.engine import Context, Severity, make, rule
from bidoctor.rules.helpers import (
    FREQUENT_LOSSES_PER_DAY,
    fmt_rate,
    per_day,
    recent_losses,
    window_days,
)

CAT = "Network"

WIFI_FIX = [
    "Check the camera's Wi-Fi signal and move the access point or mesh node closer, "
    "or wire the camera if it has an Ethernet port.",
    "Lower the camera's bitrate or frame rate in its own settings (for example 15 fps); "
    "Blue Iris's frame-rate limit does not reduce what the camera sends.",
    "Give the camera a DHCP reservation so its address never changes.",
]
WIRED_FIX = [
    "Check the cable and connectors, try another switch port, and check the PoE budget.",
    "Look at the switch's port statistics for errors or link flaps if it has them.",
]


@rule(
    "NET-001",
    "Camera loses its stream often",
    CAT,
    thresholds={"losses_per_day": FREQUENT_LOSSES_PER_DAY, "high_losses_per_day": 50},
)
def frequent_loss(ctx: Context):
    if not ctx.logs:
        return
    days = window_days(ctx)
    low = ctx.threshold("NET-001", "losses_per_day")
    high = ctx.threshold("NET-001", "high_losses_per_day")
    for log_name, sig in sorted(ctx.logs.signal.items()):
        losses = recent_losses(ctx, sig)
        rate = per_day(len(losses), days)
        if rate < low or rate == 0:
            continue
        cam = ctx.camera_for_log_name(log_name)
        name = cam.name if cam else log_name
        link = ctx.connection(cam) if cam else None
        sev = Severity.HIGH if rate >= high else Severity.MEDIUM
        yield make(
            "NET-001",
            sev,
            f"{name} lost its stream {rate:.0f} times a day on average. Each loss is a gap "
            "in recording and live view until Blue Iris reconnects.",
            evidence=[
                f"Stream losses: {fmt_rate(len(losses), days)}",
                f"Reconnect attempts: {sig.retries}, socket errors: {sig.socket_errors}",
                f"Connection: {link or 'unknown (tag it with bidoctor setup)'}",
            ],
            fix=WIRED_FIX if link == "wired" else WIFI_FIX,
            subject=name,
        )


@rule("NET-002", "Stream losses happen mostly in daylight", CAT)
def daylight_losses(ctx: Context):
    loc = ctx.location()
    if not ctx.logs or not loc:
        return
    lat, lon, source = loc
    for log_name, sig in sorted(ctx.logs.signal.items()):
        losses = recent_losses(ctx, sig)
        if len(losses) < 30:
            continue
        aware = [ctx.aware(t) for t in losses]
        day = sum(1 for t in aware if sun.is_daylight(t, lat, lon))
        share = day / len(aware)
        # Each day uses its own UTC offset, so a daylight-saving change in the window
        # does not shift the expected daylight share.
        offsets: dict = {}
        for t in aware:
            offsets.setdefault(t.date(), timezone(t.utcoffset() or timedelta(0)))
        expected = sum(sun.daylight_fraction(d, lat, lon, off) for d, off in offsets.items()) / len(
            offsets
        )
        if share < 0.75 or share < expected + 0.25:
            continue
        cam = ctx.camera_for_log_name(log_name)
        name = cam.name if cam else log_name
        yield make(
            "NET-002",
            Severity.MEDIUM,
            f"{share:.0%} of {name}'s stream losses happened between dawn and dusk, although "
            f"daylight is only about {expected:.0%} of the day. Cameras send much more data "
            "in daylight (colour, detail, motion); a weak link that copes at night can fail "
            "by day.",
            evidence=[
                f"{day} of {len(losses)} stream losses in daylight",
                f"Day and night from civil dawn/dusk at {lat:.2f}, {lon:.2f} ({source})",
            ],
            fix=WIFI_FIX,
            subject=name,
        )


PING_THRESHOLDS = {"loss_pct": 5, "p95_ms": 300, "high_loss_pct": 20, "high_p95_ms": 1000}


def poor_link(ctx: Context, loss: float, p95: float) -> bool:
    """NET-003's limits for a poor link. API-002 uses them too, so the two agree."""
    return loss >= ctx.threshold("NET-003", "loss_pct") or p95 >= ctx.threshold("NET-003", "p95_ms")


@rule("NET-003", "High latency or packet loss to a device", CAT, thresholds=PING_THRESHOLDS)
def ping_quality(ctx: Context):
    for p in ctx.probes:
        if not p.sent or not p.reachable:
            continue
        p95 = p.percentile(95) or 0
        loss = p.loss_pct
        if not poor_link(ctx, loss, p95):
            continue
        high = loss >= ctx.threshold("NET-003", "high_loss_pct") or p95 >= ctx.threshold(
            "NET-003", "high_p95_ms"
        )
        sev = Severity.HIGH if high else Severity.MEDIUM
        yield make(
            "NET-003",
            sev,
            f"{p.name} ({p.address}) answered {p.received} of {p.sent} pings, with "
            f"{p95:.0f} ms latency at the 95th percentile.",
            evidence=[
                f"Packet loss {loss:.0f}%",
                f"Latency median {p.median_ms or 0:.0f} ms, 95th percentile {p95:.0f} ms, "
                f"max {max(p.rtts) if p.rtts else 0:.0f} ms",
                "A healthy wired camera answers in under 5 ms; Wi-Fi in under 50 ms.",
            ],
            fix=WIFI_FIX,
            subject=p.name,
        )


@rule("NET-004", "Device did not respond during the scan", CAT)
def unreachable(ctx: Context):
    internet_ok = any(p.name == "Internet" and p.reachable for p in ctx.probes)
    for p in ctx.probes:
        if not p.sent or p.reachable:
            continue
        if p.name == "Router" and internet_ok:
            yield make(
                "NET-004",
                Severity.INFO,
                f"The router ({p.address}) did not answer pings, but the internet did, so "
                "traffic is getting through. Many routers ignore pings.",
                evidence=[f"{p.sent} pings sent, none answered", "Internet test answered"],
                fix=[
                    "Nothing to do unless other devices have problems. If this PC has more "
                    "than one network adapter, check that the right one is used.",
                ],
                subject=p.name,
            )
            continue
        yield make(
            "NET-004",
            Severity.HIGH,
            f"{p.name} ({p.address}) did not answer pings or accept a connection on "
            f"port {p.port or '-'} during the scan.",
            evidence=[f"{p.sent} pings sent, none answered"]
            + ([f"Port {p.port}: 0 of {p.port_checks} connections"] if p.port else []),
            fix=[
                "Check that the device is powered and on the network, and that its "
                "address in Blue Iris is still correct (it may have changed by DHCP).",
                "Some cameras ignore pings; if Blue Iris shows the camera working, the "
                "port check is the better indicator.",
            ],
            subject=p.name,
        )


@rule("NET-005", "Wired camera loses its stream", CAT)
def unstable_wired(ctx: Context):
    if not ctx.logs or not ctx.bi:
        return
    days = window_days(ctx)
    for log_name, sig in ctx.logs.signal.items():
        cam = ctx.camera_for_log_name(log_name)
        if not cam or ctx.connection(cam) != "wired":
            continue
        losses = recent_losses(ctx, sig)
        rate = per_day(len(losses), days)
        # From NET-001's limit up, NET-001 reports the camera.
        if rate < 1 or rate >= ctx.threshold("NET-001", "losses_per_day"):
            continue
        yield make(
            "NET-005",
            Severity.MEDIUM,
            f"{cam.name} is wired but lost its stream {rate:.1f} times a day. Wired cameras "
            "should almost never drop.",
            evidence=[f"Stream losses: {fmt_rate(len(losses), days)}"],
            fix=WIRED_FIX,
            subject=cam.name,
        )


@rule("NET-006", "Wi-Fi cameras drop far more than wired ones", CAT)
def wifi_vs_wired(ctx: Context):
    if not ctx.logs or not ctx.bi:
        return
    days = window_days(ctx)
    rates: dict[str, list[float]] = {"wifi": [], "wired": []}
    for c in ctx.bi.cameras:
        link = ctx.connection(c)
        if link not in rates or not c.enabled:
            continue
        sig = ctx.logs.signal.get(c.short_name) or ctx.logs.signal.get(c.name)
        n = len(recent_losses(ctx, sig)) if sig else 0
        rates[link].append(per_day(n, days))
    if not rates["wifi"] or not rates["wired"]:
        return
    wifi = sum(rates["wifi"]) / len(rates["wifi"])
    wired = sum(rates["wired"]) / len(rates["wired"])
    if wifi >= 5 and wifi >= 5 * max(wired, 0.2):
        yield make(
            "NET-006",
            Severity.INFO,
            f"Wi-Fi cameras lost their stream {wifi:.0f} times a day on average, wired "
            f"cameras {wired:.1f} times. The problem is the wireless links, not Blue Iris "
            "or the PC's network connection.",
            evidence=[
                f"{len(rates['wifi'])} Wi-Fi and {len(rates['wired'])} wired cameras compared "
                f"over {days:.0f} days"
            ],
            fix=WIFI_FIX,
        )
