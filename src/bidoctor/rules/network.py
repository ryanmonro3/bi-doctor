"""Network and camera-link rules (from Blue Iris log history and the scan ping test)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from bidoctor.core import sun, timefmt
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
    thresholds={
        "losses_per_day": FREQUENT_LOSSES_PER_DAY,
        "wired_losses_per_day": 1,
        "high_losses_per_day": 50,
    },
)
def frequent_loss(ctx: Context):
    """Stream losses per camera, with a lower limit for wired cameras, which should almost
    never drop (this took over NET-005 in 0.5)."""
    if not ctx.logs:
        return
    days = window_days(ctx)
    low = ctx.threshold("NET-001", "losses_per_day")
    wired_low = ctx.threshold("NET-001", "wired_losses_per_day")
    high = ctx.threshold("NET-001", "high_losses_per_day")
    for log_name, sig in sorted(ctx.logs.signal.items()):
        losses = recent_losses(ctx, sig)
        rate = per_day(len(losses), days)
        cam = ctx.camera_for_log_name(log_name)
        name = cam.name if cam else log_name
        link = ctx.connection(cam) if cam else None
        if rate == 0 or rate < (wired_low if link == "wired" else low):
            continue
        sev = Severity.HIGH if rate >= high else Severity.MEDIUM
        text = (
            f"{name} lost its stream {rate:.0f} times a day on average. Each loss is a gap "
            "in recording and live view until Blue Iris reconnects."
        )
        if link == "wired" and rate < low:
            text = (
                f"{name} is wired but lost its stream {rate:.1f} times a day. Wired cameras "
                "should almost never drop, so this points at the cable, the switch port or "
                "power over Ethernet."
            )
        f = make(
            "NET-001",
            sev,
            text,
            evidence=[
                f"Stream losses: {fmt_rate(len(losses), days)}",
                f"Reconnect attempts: {sig.retries}, socket errors: {sig.socket_errors}",
                f"Connection: {link or 'unknown (tag it with bidoctor setup)'}",
            ],
            fix=WIRED_FIX if link == "wired" else WIFI_FIX,
            subject=name,
        )
        if link == "wired" and rate < low:
            f.scope = "NET-005"  # what NET-005 reported; a moved NET-005 mute covers it
        yield f


@dataclass
class HourPattern:
    """A camera's stream losses that cluster at certain local clock hours."""

    total: int
    counts: list[int]  # losses per local hour, 0-23
    busy: set[int]  # the hours that hold busy_share of the losses
    busy_losses: int
    days: int  # days with losses
    held_days: int  # days on which most losses were in the busy hours
    blocks: list[tuple[int, int]]  # (first hour, length) of runs of 3 hours or more
    spikes: list[int]  # busy hours on their own, well above the median hour
    sharp: bool  # the main block starts and stops abruptly


BUSY_LEVEL = 2  # a busy hour has at least this many times the typical hour's losses
PEAK_SHARE = 0.2  # ...and at least this share of the worst hour's


def _runs(hours: set[int]) -> list[tuple[int, int]]:
    """Runs of consecutive hours as (first, length); a run may wrap past midnight."""
    if len(hours) == 24:
        return [(0, 24)]
    out = []
    for h in sorted(hours):
        if (h - 1) % 24 in hours:
            continue  # not the first hour of a run
        n = 1
        while (h + n) % 24 in hours:
            n += 1
        out.append((h, n))
    return out


def hour_pattern(ctx: Context, losses: list[datetime]) -> HourPattern | None:
    """The busy hours of a camera's losses, or None when there is no daily pattern.

    Log times are local clock times, so a schedule that follows the clock stays in the
    same hour across a daylight-saving change."""
    th = lambda name: ctx.threshold("NET-007", name)  # noqa: E731
    by_day: dict = {}
    for t in losses:
        by_day.setdefault(t.date(), []).append(t.hour)
    if len(losses) < th("min_losses") or len(by_day) < th("min_days"):
        return None
    counts = [0] * 24
    for t in losses:
        counts[t.hour] += 1
    # Typical: a quiet hour (the 25th percentile), so a block covering half the day or more
    # does not raise it. Busy: at least BUSY_LEVEL times typical and PEAK_SHARE of the
    # worst hour. A single hour between two busy ones is filled in when it is still above the
    # quiet level, so one quieter hour does not split a block, but two separate
    # spikes stay separate.
    quiet = sorted(counts)[6]
    typical = max(quiet, 1)
    floor = max(BUSY_LEVEL * typical, PEAK_SHARE * max(counts))
    busy = {h for h in range(24) if counts[h] >= floor}
    busy |= {
        h for h in range(24)
        if h not in busy and (h - 1) % 24 in busy and (h + 1) % 24 in busy
        and counts[h] > quiet
    }  # fmt: skip
    held = sum(counts[h] for h in busy)
    if not busy or len(busy) > th("max_busy_hours") or held < len(losses) * th("busy_share") / 100:
        return None  # spread over the day: NET-001's finding, not a pattern
    held_days = sum(1 for hs in by_day.values() if sum(h in busy for h in hs) * 2 > len(hs))
    if held_days < 0.6 * len(by_day):
        return None  # a few bad days, not a daily pattern
    runs = _runs(busy)
    blocks = sorted((r for r in runs if r[1] >= 3), key=lambda r: -sum(_hours_counts(counts, r)))
    spikes = sorted(
        h for start, n in runs if n <= 2 for h in _span(start, n)
        if counts[h] >= th("spike_ratio") * typical
    )  # fmt: skip
    sharp = False
    if blocks:
        start, n = blocks[0]
        inside = sum(_hours_counts(counts, blocks[0])) / n
        edges = (counts[(start - 1) % 24], counts[(start + n) % 24])
        sharp = all(e * th("edge_ratio") < inside for e in edges)
    return HourPattern(len(losses), counts, busy, held, len(by_day), held_days, blocks, spikes,
                       sharp)  # fmt: skip


def _span(start: int, n: int) -> list[int]:
    return [(start + i) % 24 for i in range(n)]


def _hours_counts(counts: list[int], run: tuple[int, int]) -> list[int]:
    return [counts[h] for h in _span(*run)]


def _when(p: HourPattern) -> str:
    """ "between 06:00 and 17:00, and at 01:00 and 03:00"."""
    parts = [f"between {timefmt.hour(s)} and {timefmt.hour(s + n)}" for s, n in p.blocks]
    single = sorted(
        h for s, n in _runs(p.busy) if n <= 2 for h in _span(s, n)
    )  # every short run, spike or not
    if single:
        times = [timefmt.hour(h) for h in single]
        at = times[0] if len(times) == 1 else ", ".join(times[:-1]) + " and " + times[-1]
        parts.append(f"at {at}")
    return ", and ".join(parts)


def _daylight(ctx: Context, losses: list[datetime], block: tuple[int, int]) -> tuple[str, str]:
    """("follows" | "not" | "unclear" | "unknown", evidence line) for the main block."""
    loc = ctx.location()
    if not loc:
        return "unknown", "Location not set: cannot compare with daylight (run bidoctor setup)"
    lat, lon, source = loc
    dawns, dusks = [], []
    for d in sorted({t.date() for t in losses}):
        off = ctx.aware(datetime(d.year, d.month, d.day, 12)).utcoffset() or timedelta(0)
        tw = sun.civil_twilight(d, lat, lon, timezone(off))
        if tw:
            dawns.append(tw[0].hour + tw[0].minute / 60)
            dusks.append(tw[1].hour + tw[1].minute / 60)
    if not dawns:
        return "unknown", "No dawn or dusk at this latitude in the period"
    dawn, dusk = sorted(dawns)[len(dawns) // 2], sorted(dusks)[len(dusks) // 2]
    start, n = block
    end = start + n

    def gap(a: float, b: float) -> float:
        return min(abs(a - b), 24 - abs(a - b))

    off_by = max(gap(start, dawn), gap(end % 24, dusk))
    verdict = "follows" if off_by <= 1 else "not" if off_by >= 2 else "unclear"
    line = (
        f"Civil dawn about {int(dawn):02d}:{int(dawn % 1 * 60):02d}, dusk about "
        f"{int(dusk):02d}:{int(dusk % 1 * 60):02d} at {lat:.2f}, {lon:.2f} ({source})"
    )
    return verdict, line


DAYLIGHT_FIX = [
    "Lower the camera's bitrate in its own web page, or use variable bitrate with a cap: "
    "cameras send much more data in daylight (colour, detail, motion).",
    "Improve the Wi-Fi signal, or wire the camera.",
    "Check the camera's day and night switching; a camera that switches often in "
    "changing light can drop its stream.",
]
SCHEDULE_FIX = [
    "Look for something that runs on a timer during these hours near the camera or its "
    "access point: pumps, heaters, motors or other wireless devices, or heavy use of the "
    "same Wi-Fi then.",
    "Try another Wi-Fi channel, and compare a day with the suspected device turned off.",
]
SPIKE_FIX = [
    "Look for scheduled jobs at these times: an automatic reboot of the camera, router or "
    "access point, firmware checks, backups, or Windows tasks.",
]
SHARED_FIX = (
    "Several cameras share these hours: start with what they have in common, such as the "
    "access point, its channel or its power."
)


@rule(
    "NET-007",
    "Stream losses happen at certain times of day",
    CAT,
    thresholds={"min_losses": 30, "min_days": 5, "busy_share": 75, "max_busy_hours": 16,
                "edge_ratio": 3, "spike_ratio": 4},
)  # fmt: skip
def time_of_day_losses(ctx: Context):
    if not ctx.logs:
        return
    found: dict[str, tuple[str, list[datetime], HourPattern]] = {}
    for log_name, sig in sorted(ctx.logs.signal.items()):
        losses = recent_losses(ctx, sig)
        p = hour_pattern(ctx, losses)
        if p:
            cam = ctx.camera_for_log_name(log_name)
            found[log_name] = (cam.name if cam else log_name, losses, p)
    for log_name, (name, losses, p) in found.items():
        others = [
            n for other, (n, _, q) in found.items()
            if other != log_name and len(p.busy & q.busy) * 2 >= len(p.busy | q.busy)
        ]  # fmt: skip
        share = p.busy_losses / p.total
        summary = f"{share:.0%} of {name}'s stream losses were {_when(p)}."
        evidence = [
            f"Losses per hour, {timefmt.hour(0)} to {timefmt.hour(23)}: "
            + " | ".join(" ".join(str(c) for c in p.counts[i : i + 6]) for i in range(0, 24, 6)),
            f"The pattern held on {p.held_days} of {p.days} days with losses",
        ]
        fix: list[str] = []
        if p.blocks:
            verdict, line = _daylight(ctx, losses, p.blocks[0])
            evidence.append(line)
            same = (
                " They start and stop at about the same times every day"
                if p.sharp
                else " They keep to the same hours every day"
            )
            if verdict == "follows":
                summary += " They follow daylight: they start around dawn and stop around dusk."
                fix += DAYLIGHT_FIX
            elif verdict == "not":
                summary += same + ", not with daylight, which points to something on a schedule."
                fix += SCHEDULE_FIX
            else:  # close to dawn and dusk but not on them, or no location: both causes
                summary += same + "; daylight or something on a schedule could explain it."
                fix += DAYLIGHT_FIX + SCHEDULE_FIX
        if p.spikes:
            spikes = ", ".join(timefmt.hour(h) for h in p.spikes)
            if not p.blocks:
                summary += " Losses at the same hour every day point to a scheduled job."
            evidence.append(f"Hours well above the rest of the day: {spikes}")
            fix += SPIKE_FIX
        if not fix:
            fix = SCHEDULE_FIX + SPIKE_FIX
        if others:
            summary += f" {_names(others)} show the same hours."
            evidence.append(f"Same hours: {', '.join(others)}")
            fix.insert(0, SHARED_FIX)
        yield make("NET-007", Severity.MEDIUM, summary, evidence=evidence, fix=fix, subject=name)


def _names(names: list[str]) -> str:
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]


PING_THRESHOLDS = {
    "loss_pct": 5, "p95_ms": 300, "high_loss_pct": 20, "high_p95_ms": 1000,
    "poor_hours_per_week": 7,
}  # fmt: skip
HISTORY_DAYS = 7
HISTORY_MIN_HOURS = 24  # hours of ping history needed before it is used
MIN_POOR_HOURS = 3  # with less than a week of history, the limit scales down to this
RECENT_DAYS = 3  # trend: the last 3 days against the days before


def poor_link(ctx: Context, loss: float, p95: float) -> bool:
    """NET-003's limits for a poor link. API-002 uses them too, so the two agree."""
    return loss >= ctx.threshold("NET-003", "loss_pct") or p95 >= ctx.threshold("NET-003", "p95_ms")


def _high(ctx: Context, loss: float, p95: float) -> bool:
    return loss >= ctx.threshold("NET-003", "high_loss_pct") or p95 >= ctx.threshold(
        "NET-003", "high_p95_ms"
    )


@dataclass
class PingHistory:
    hours: int  # hours with ping data in the window
    poor: list[int]  # start of each hour that was poor
    worst: tuple[int, float, float]  # (hour, loss %, p95 ms) of the worst hour
    recent_rate: float  # poor hours a day in the last RECENT_DAYS
    earlier_rate: float  # ...and before that


def ping_history(ctx: Context, key: str) -> PingHistory | None:
    """A device's last week from the monitor's hourly ping summaries (read-only), or None
    without enough of it."""
    store = ctx.store
    if store is None:
        return None
    latest = store.latest_sample_ts()
    if not latest:
        return None
    since = latest - HISTORY_DAYS * 86400
    rows = store.samples("loss_pct", key, since, latest + 60, hourly=True, source="ping")
    loss = {s.ts: s.value for s in rows if s.value is not None}
    if len(loss) < HISTORY_MIN_HOURS:
        return None
    p95 = {}
    for s in store.samples("rtt_ms", key, since, latest + 60, hourly=True, source="ping"):
        v = s.p95 if s.p95 is not None else s.value
        if v is not None:
            p95[s.ts] = v
    poor = sorted(h for h, v in loss.items() if poor_link(ctx, v, p95.get(h, 0.0)))
    worst = max(loss, key=lambda h: (loss[h], p95.get(h, 0.0)))
    if p95 and max(p95.values()) / ctx.threshold("NET-003", "p95_ms") > loss[worst] / max(
        ctx.threshold("NET-003", "loss_pct"), 0.1
    ):
        worst = max(p95, key=p95.get)  # the slowest hour, if latency is the worse problem
    split = latest - RECENT_DAYS * 86400
    first = min(loss)
    recent_days = max((latest - max(split, first)) / 86400, 0.5)
    earlier_days = max((split - first) / 86400, 0.0)
    recent = sum(1 for h in poor if h >= split)
    return PingHistory(
        hours=len(loss),
        poor=poor,
        worst=(worst, loss.get(worst, 0.0), p95.get(worst, 0.0)),
        recent_rate=recent / recent_days,
        earlier_rate=(len(poor) - recent) / earlier_days if earlier_days >= 1 else -1.0,
    )


def _device_key(ctx: Context, name: str) -> str | None:
    """The monitor's subject key for a probe's device name."""
    if name in ("Router", "Internet"):
        return f"device:{name.lower()}"
    for c in ctx.bi.cameras if ctx.bi else []:
        if c.name == name:
            return f"camera:{c.short_name.lower()}"
    return None


def _trend(h: PingHistory) -> str:
    if h.earlier_rate < 0:
        return "Not enough days yet to say whether it is getting better or worse."
    if h.recent_rate > 1.5 * h.earlier_rate + 0.5:
        return (f"Getting worse: {h.recent_rate:.1f} poor hours a day in the last {RECENT_DAYS} "
                f"days, {h.earlier_rate:.1f} before.")  # fmt: skip
    if h.earlier_rate > 1.5 * h.recent_rate + 0.5:
        return (f"Getting better: {h.recent_rate:.1f} poor hours a day in the last {RECENT_DAYS} "
                f"days, {h.earlier_rate:.1f} before.")  # fmt: skip
    return f"About the same all week ({h.recent_rate:.1f} poor hours a day lately)."


@rule("NET-003", "High latency or packet loss to a device", CAT, thresholds=PING_THRESHOLDS)
def ping_quality(ctx: Context):
    """With the monitor (0.5): judged on the last week of its pings, so a link that is poor
    for hours every day is reported even if the scan's minute looked fine, and one bad
    minute does not decide it. Without it: the scan's network test."""
    names = [p.name for p in ctx.probes]
    if ctx.store is not None and ctx.bi:
        names += [c.name for c in ctx.bi.cameras if c.enabled and c.name not in names]
        names += [n for n in ("Router", "Internet") if n not in names]
    by_name = {p.name: p for p in ctx.probes}
    need = ctx.threshold("NET-003", "poor_hours_per_week") * HISTORY_DAYS / 7
    for name in names:
        key = _device_key(ctx, name)
        hist = ping_history(ctx, key) if key else None
        if hist is not None:
            scaled = need * hist.hours / (HISTORY_DAYS * 24)
            if len(hist.poor) < max(scaled, MIN_POOR_HOURS):
                continue
            when, loss, p95 = hist.worst
            sev = Severity.HIGH if _high(ctx, loss, p95) else Severity.MEDIUM
            from datetime import datetime

            from bidoctor.core import timefmt

            at = datetime.fromtimestamp(when, ctx.tz)
            yield make(
                "NET-003",
                sev,
                f"The link to {name} was poor for {len(hist.poor)} of the last {hist.hours} "
                f"hours (packet loss of {ctx.threshold('NET-003', 'loss_pct'):g}% or more, or "
                f"slow answers).",
                evidence=[
                    f"Worst hour: {timefmt.stamp(at)}, {loss:.0f}% packet loss, "
                    f"95th percentile {p95:.0f} ms",
                    _trend(hist),
                    f"From the monitor's pings over the last {HISTORY_DAYS} days",
                    "A healthy wired camera answers in under 5 ms; Wi-Fi in under 50 ms.",
                ],
                fix=WIFI_FIX,
                subject=name,
            )
            continue
        p = by_name.get(name)
        if p is None or not p.sent or not p.reachable:
            continue
        p95 = p.percentile(95) or 0
        loss = p.loss_pct
        if not poor_link(ctx, loss, p95):
            continue
        sev = Severity.HIGH if _high(ctx, loss, p95) else Severity.MEDIUM
        yield make(
            "NET-003",
            sev,
            f"{p.name} ({p.address}) answered {p.received} of {p.sent} pings, with "
            f"{p95:.0f} ms latency at the 95th percentile.",
            evidence=[
                f"Packet loss {loss:.0f}%",
                f"Latency median {p.median_ms or 0:.0f} ms, 95th percentile {p95:.0f} ms, "
                f"max {max(p.rtts) if p.rtts else 0:.0f} ms",
                "From the scan's network test (no monitor history for this device)",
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


def summary(ctx: Context) -> list[str]:
    """Lines for the top of the scan report: whether the losses are on the Wi-Fi links,
    and whether every camera dropped at the same moment (replaces NET-006)."""
    from bidoctor.analysis import triage

    if not ctx.logs or not ctx.bi:
        return []
    days = window_days(ctx)
    rates: dict[str, list[float]] = {"wifi": [], "wired": []}
    times: dict[str, list[float]] = {}
    cameras = [c for c in ctx.bi.cameras if c.enabled]
    for c in cameras:
        sig = ctx.logs.signal.get(c.short_name) or ctx.logs.signal.get(c.name)
        losses = recent_losses(ctx, sig) if sig else []
        if ctx.connection(c) in rates:
            rates[ctx.connection(c)].append(per_day(len(losses), days))
        times[c.short_name] = [t.timestamp() for t in losses]
    lines = [
        triage.link_line(rates),
        triage.same_moment_line(
            triage.same_moments(times, len(cameras), [t.timestamp() for t in ctx.logs.starts])
        ),
    ]
    return [x for x in lines if x]
