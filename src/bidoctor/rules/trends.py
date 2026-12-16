"""Trend checks (0.6): what is getting worse over days and weeks, from the monitor's
hourly summaries and events (analysis/trends.py). The other checks say how bad
something is now; these say that it changed, so a camera that has always dropped twice
an hour is not reported here, and one that went from none to ten a day is.

All need the monitor: TRD-001 at least 3 days of the current Blue Iris run, the others
at least 10 days of history (coverage input ``trend_data``).
"""

from __future__ import annotations

from datetime import date, datetime, timedelta

from bidoctor.analysis import precursors as pre
from bidoctor.analysis.changes import change_points, compare_at, describe
from bidoctor.analysis.trends import (
    BASE_DAYS,
    RECENT_DAYS,
    SPAN,
    Trend,
    by_day,
    climb,
    compare,
    load_history,
    stream_loss_days,
)
from bidoctor.core import timefmt
from bidoctor.rules.engine import Context, Severity, make, rule

CAT = "Trends"
DAY = 86400


def _end(ctx: Context) -> int | None:
    try:
        return ctx.store.latest_sample_ts() if ctx.store is not None else None
    except Exception:  # noqa: BLE001 - a store that cannot be read: nothing to judge
        return None


def _last_day(ctx: Context, end: int) -> date:
    """The day the data ends on: the window of "the last 7 days" for every series, so a
    series that stopped (a removed camera, a stopped monitor) has no recent days."""
    return datetime.fromtimestamp(end - 1, ctx.tz).date()


def _hourly(ctx, metric, key, source, since, until, p95=False) -> list[tuple[float, float]]:
    rows = ctx.store.samples(metric, key, since, until + 60, hourly=True, source=source)
    return [
        (s.ts, s.p95 if p95 and s.p95 is not None else s.value) for s in rows if s.value is not None
    ]


def _keys(ctx, source: str, metric: str) -> list[str]:
    return sorted({s.subject_key for s in ctx.store.series_list()
                   if s.source == source and s.metric == metric})  # fmt: skip


def _name(ctx: Context, key: str) -> str:
    kind, _, short = key.partition(":")
    if kind == "device":
        return short.capitalize()
    for c in ctx.bi.cameras if ctx.bi else []:
        if c.short_name.lower() == short:
            return c.name
    return short


def _window_line(t: Trend, unit: str, fmt: str = "{:.0f}") -> str:
    return (
        f"Median a day: {fmt.format(t.recent)}{unit} in the last {RECENT_DAYS} days, "
        f"{fmt.format(t.base)}{unit} in the {BASE_DAYS} days before"
    )


def _held_line(n: int, of: int, word: str) -> str:
    return f"{n} of the last {of} days {word} the {BASE_DAYS} days before (median)"


# --- TRD-001 ---------------------------------------------------------------------------


@rule("TRD-001", "Blue Iris's memory keeps climbing", CAT,
      thresholds={"mb_per_day": 50, "handles_per_day": 200, "min_days": 3,
                  "steady_pct": 80})  # fmt: skip
def memory_climbs(ctx: Context):
    """Blue Iris's private memory (or its handles) rising steadily through one run, judged
    on 6-hour medians since it last started. On the test PC: about 100 MB a day for 12
    days (3.4 to 4.5 GB), 95% steady. With the PC's commit figures, how many days until
    the commit limit at that rate."""
    end = _end(ctx)
    if not end:
        return
    since = end - 30 * DAY
    starts = [
        e.ts
        for kind in ("bi_started", "bi_restarted_after_crash")
        for e in ctx.store.events(kind, since=since, until=end + 60)
    ]
    memory_rows = _hourly(ctx, "private_mb", "process:blueiris", "perf", since, end)
    handle_rows = _hourly(ctx, "handles", "process:blueiris", "perf", since, end)
    run = max(starts, default=since)
    known = bool(starts)
    # A start the monitor missed shows as memory and handles both dropping by 30% or more
    # within an hour (one falling alone is a camera turned off, say).
    drops = {t1 for (_, v0), (t1, v1) in zip(handle_rows, handle_rows[1:], strict=False)
             if v0 and v1 < 0.7 * v0}  # fmt: skip
    for (_, v0), (t1, v1) in zip(memory_rows, memory_rows[1:], strict=False):
        if v0 and v1 < 0.7 * v0 and t1 > run and (t1 in drops or not handle_rows):
            run, known = t1, True
    for what, limit, rows in (
        ("memory", "mb_per_day", memory_rows),
        ("handles", "handles_per_day", handle_rows),
    ):
        c = climb(rows, run, ctx.threshold("TRD-001", "min_days"))
        if (
            c is None
            or c.per_day < ctx.threshold("TRD-001", limit)
            or c.steady * 100 < ctx.threshold("TRD-001", "steady_pct")
        ):
            continue
        started = timefmt.stamp(datetime.fromtimestamp(c.since, ctx.tz))
        days_run = c.hours / 24
        since_text = (
            f"since it last started ({days_run:.0f} days ago)"
            if known
            else f"over the last {days_run:.0f} days (the monitor did not see it start)"
        )
        run_line = f"{'Running since' if known else 'Data from'} {started}"
        held = f"Rise held: {c.steady:.0%} of 6-hour periods were higher than earlier ones"
        if what == "memory":
            sev, ahead = Severity.LOW, ""
            commit = _latest(ctx, "commit_gb", end)
            cap = _latest(ctx, "commit_limit_gb", end)
            ev = []
            if commit is not None and cap:
                left = (cap - commit) * 1024 / c.per_day
                sev = (Severity.HIGH if left < 7 else Severity.MEDIUM if left < 30
                       else Severity.LOW)  # fmt: skip
                ahead = (f" At this rate the PC's commit limit ({cap:.1f} GB, {commit:.1f} GB "
                         f"in use) is about {left:.0f} days away.")  # fmt: skip
                ev = [f"Committed memory: {commit:.1f} of {cap:.1f} GB"]
            yield make(
                "TRD-001",
                sev,
                f"Blue Iris's memory has grown by about {c.per_day:.0f} MB a day {since_text}: "
                f"from {c.start_value / 1024:.1f} GB to {c.now_value / 1024:.1f} GB.{ahead}",
                evidence=[run_line, held, *ev],
                fix=_FIX,
                subject="memory",
            )
        else:
            yield make(
                "TRD-001",
                Severity.LOW,
                f"Blue Iris's open handles have grown by about {c.per_day:.0f} a day "
                f"{since_text}: from {c.start_value:,.0f} to {c.now_value:,.0f}. Handles that "
                "only grow usually mean something is not released.",
                evidence=[run_line, held],
                fix=_FIX,
                subject="handles",
                title="Blue Iris's handles keep climbing",
            )


_FIX = [
    "Restarting Blue Iris frees it for now.",
    "If it began after a Blue Iris update, tell Blue Iris support: the version, the rate "
    "and the dashboard's memory graph.",
]


def _latest(ctx: Context, metric: str, end: int) -> float | None:
    rows = ctx.store.samples(metric, "system:memory", end - 3600, end + 60, source="perf")
    vals = [s.value for s in rows if s.value is not None]
    return vals[-1] if vals else None


# --- TRD-002 to TRD-005: the last 7 days against the 14 before -------------------------


@rule("TRD-002", "A link is getting worse", CAT,
      thresholds={"ratio": 1.5, "min_ms": 20, "loss_points": 2, "worse_days": 5})  # fmt: skip
def link_worse(ctx: Context):
    """Ping times (each hour's 95th percentile) or packet loss to a camera, the router or
    the internet, higher in the last 7 days than in the 14 before, on most days. NET-003
    says whether the link is poor; this says it got worse."""
    end = _end(ctx)
    if not end:
        return
    since, need = end - SPAN, ctx.threshold("TRD-002", "worse_days")
    last = _last_day(ctx, end)
    for key in _keys(ctx, "ping", "rtt_ms"):
        lines = []
        rtt = compare(
            by_day(_hourly(ctx, "rtt_ms", key, "ping", since, end, p95=True), ctx.tz), last
        )
        if (
            rtt
            and rtt.recent >= ctx.threshold("TRD-002", "ratio") * rtt.base
            and rtt.change >= ctx.threshold("TRD-002", "min_ms")
            and rtt.above >= need
        ):
            lines += [
                "Ping time (95th percentile) " + _window_line(rtt, " ms").lower(),
                _held_line(rtt.above, rtt.recent_n, "slower than"),
            ]
        mean = lambda v: sum(v) / len(v)  # noqa: E731
        loss = compare(
            by_day(_hourly(ctx, "loss_pct", key, "ping", since, end), ctx.tz, mean), last
        )
        if loss and loss.change >= ctx.threshold("TRD-002", "loss_points") and loss.above >= need:
            lines += [
                "Packet loss " + _window_line(loss, "%", "{:.1f}").lower(),
                _held_line(loss.above, loss.recent_n, "lost more than"),
            ]
        if not lines:
            continue
        name = _name(ctx, key)
        yield make(
            "TRD-002",
            Severity.LOW,
            f"The link to {name} is worse than it was: over the last {RECENT_DAYS} days its "
            f"{'ping times' if lines[0].startswith('Ping') else 'packet loss'} rose against "
            f"the {BASE_DAYS} days before, on most days.",
            evidence=lines,
            fix=[
                "Look for what changed when it started: a new device or access point, a "
                "moved camera, a cable, firmware (the dashboard's timeline and your notes).",
                "NET-003 shows whether the link is now poor, and its worst hour.",
            ],
            subject=name,
            subject_key=key,
        )


@rule("TRD-003", "A camera's stream losses are rising", CAT,
      thresholds={"ratio": 2, "min_per_day": 3, "worse_days": 5})  # fmt: skip
def losses_rising(ctx: Context):
    """Stream losses a day per camera (the monitor's log events), on the days the monitor
    was recording: the last 7 against the 14 before."""
    end = _end(ctx)
    if not end or not ctx.bi:
        return
    last = _last_day(ctx, end)
    # 0 on the days it recorded (12 hours of pings or more); the day in progress is left out
    days = stream_loss_days(ctx.store, end - SPAN, end, ctx.tz, exclude=last)
    for cam in ctx.bi.cameras:
        key = f"camera:{cam.short_name.lower()}"
        if not cam.enabled or key not in days:  # no stream loss logged at all
            continue
        t = compare(days[key], last - timedelta(days=1))
        if (
            not t
            or t.recent < ctx.threshold("TRD-003", "ratio") * t.base
            or t.change < ctx.threshold("TRD-003", "min_per_day")
            or t.above < ctx.threshold("TRD-003", "worse_days")
        ):
            continue
        yield make(
            "TRD-003",
            Severity.LOW,
            f"{cam.name} loses its stream more often than it did: about {t.recent:.0f} times "
            f"a day in the last {RECENT_DAYS} days, {t.base:.0f} in the {BASE_DAYS} days "
            "before.",
            evidence=[_window_line(t, " stream losses"), _held_line(t.above, t.recent_n, "above")],
            fix=[
                "Look for what changed when it started (the dashboard's timeline, your "
                "notes): the camera's firmware or settings, its access point, its cable.",
                "NET-001 shows how often it drops now; NET-007 whether at certain hours.",
            ],
            subject=cam.name,
            subject_key=key,
        )


@rule("TRD-004", "A camera sends fewer frames than it used to", CAT,
      thresholds={"drop_pct": 20, "min_fps": 2, "worse_days": 5})  # fmt: skip
def fewer_frames(ctx: Context):
    """A camera's frame rate (Blue Iris's live figure, median a day) lower in the last 7
    days than in the 14 before. API-002 compares the last minutes with the last 3 days;
    this catches a slow slide over weeks."""
    end = _end(ctx)
    if not end:
        return
    since, last = end - SPAN, _last_day(ctx, end)
    for key in _keys(ctx, "api", "fps"):
        t = compare(by_day(_hourly(ctx, "fps", key, "api", since, end), ctx.tz), last)
        if (
            not t
            or t.recent > t.base * (1 - ctx.threshold("TRD-004", "drop_pct") / 100)
            or -t.change < ctx.threshold("TRD-004", "min_fps")
            or t.below < ctx.threshold("TRD-004", "worse_days")
        ):
            continue
        name = _name(ctx, key)
        yield make(
            "TRD-004",
            Severity.LOW,
            f"{name} sends fewer frames than it used to: about {t.recent:.1f} a second in "
            f"the last {RECENT_DAYS} days, {t.base:.1f} in the {BASE_DAYS} days before.",
            evidence=[_window_line(t, " fps", "{:.1f}"), _held_line(t.below, t.recent_n, "below")],
            fix=[
                "Check the camera's own frame rate and bitrate settings (a firmware update "
                "can reset them), and its link (NET-003, TRD-002).",
            ],
            subject=name,
            subject_key=key,
        )


@rule("TRD-005", "AI checks are getting slower", CAT,
      thresholds={"ratio": 1.5, "min_ms": 300, "worse_days": 5})  # fmt: skip
def ai_slower(ctx: Context):
    """How long Blue Iris's AI takes per check on a camera (median a day), in the last 7
    days against the 14 before. AI-001 says whether it is slow; this says it got slower."""
    end = _end(ctx)
    if not end:
        return
    since, last = end - SPAN, _last_day(ctx, end)
    for key in _keys(ctx, "bilog", "ai_ms"):
        t = compare(by_day(_hourly(ctx, "ai_ms", key, "bilog", since, end), ctx.tz), last)
        if (
            not t
            or t.recent < ctx.threshold("TRD-005", "ratio") * t.base
            or t.change < ctx.threshold("TRD-005", "min_ms")
            or t.above < ctx.threshold("TRD-005", "worse_days")
        ):
            continue
        name = _name(ctx, key)
        yield make(
            "TRD-005",
            Severity.LOW,
            f"Blue Iris's AI takes longer on {name} than it did: {t.recent / 1000:.1f} s a "
            f"check in the last {RECENT_DAYS} days, {t.base / 1000:.1f} s in the "
            f"{BASE_DAYS} days before.",
            evidence=[_window_line(t, " ms"), _held_line(t.above, t.recent_n, "slower than")],
            fix=[
                "Look for what changed when it started: a new AI model, more objects or "
                "zones, a Blue Iris update, the graphics driver (AI-003).",
                "AI-001 shows how slow it is now.",
            ],
            subject=name,
            subject_key=key,
        )


# --- TRD-006 ---------------------------------------------------------------------------


@rule("TRD-006", "Things got worse after a Blue Iris update", CAT,
      thresholds={"min_worse": 2, "within_days": 14})  # fmt: skip
def worse_after_update(ctx: Context):
    """After the latest Blue Iris update within ``within_days``: the days since against the
    same number of days before (at least 2 each side, at most 7). Reported when at least
    ``min_worse`` series got worse and more got worse than better, or crashes became more
    frequent (medium). Timing evidence, not proof the update is the cause."""
    end = _end(ctx)
    first = ctx.store.first_hourly_ts() if end else None
    if not end or not first:
        return
    since = end - int(ctx.threshold("TRD-006", "within_days")) * DAY
    updates = [c for c in change_points(ctx.store, since, end) if "update" in c.kinds]
    if not updates:
        return
    c = updates[-1]
    history = load_history(ctx.store, c.ts - 7 * DAY, end)
    crashes = pre.unplanned_crashes(ctx.store, c.ts - 7 * DAY, end + 1)
    r = compare_at(history, c.ts, first, end, crashes)
    if r["window_days"] < 2:
        return
    worse = [x for x in r["rows"] if x["verdict"] == "worse"]
    # Blue Iris's own memory, handles and CPU start again from low values after the restart
    # that an update causes: that is not the update making things better.
    better = [
        x for x in r["rows"] if x["verdict"] == "better" and not x["subject"].startswith("process:")
    ]
    more_crashes = r["crashes_after"] >= 2 and r["crashes_after"] > r["crashes_before"]
    if not more_crashes and not (
        len(worse) >= ctx.threshold("TRD-006", "min_worse") and len(worse) > len(better)
    ):
        return
    days = r["window_days"]
    when = timefmt.stamp(datetime.fromtimestamp(c.ts, ctx.tz))
    version = f" to {c.to_version}" if c.to_version else ""
    ev = [f"Updated {when}; the {days} days since against the {days} days before"]
    ev += [describe(x, _name(ctx, x["subject"])) for x in worse[:5]]
    if len(worse) > 5:
        ev.append(f"and {len(worse) - 5} more that got worse")
    ev.append(f"{len(better)} got better, {r['same']} stayed about the same")
    if r["crashes_before"] or r["crashes_after"]:
        ev.append(f"Crashes: {r['crashes_before']} before, {r['crashes_after']} after")
    yield make(
        "TRD-006",
        Severity.MEDIUM if more_crashes else Severity.LOW,
        f"Since Blue Iris was updated{version} ({when}), {len(worse)} things got worse"
        + (
            f" and crashes went from {r['crashes_before']} to {r['crashes_after']}"
            if more_crashes
            else ""
        )  # fmt: skip
        + f", against the {days} days before. This is timing, not proof that the update is "
        "the cause.",
        evidence=ev,
        fix=[
            "Check the dashboard's 'What changed' section for the full list, and Blue Iris's "
            "release notes for the version.",
            "If it is clearly the update, tell Blue Iris support the version and the figures "
            "above; the previous version can be installed again from Blue Iris's site.",
        ],
        subject=c.to_version or "update",
        subject_key=f"update:{(c.to_version or 'update').lower()}",
    )


# --- TRD-007 and TRD-008: what comes before ---------------------------------------------

LOOKBACK = 28 * DAY  # the per-minute data the monitor keeps (30 days by default)


def _span_start(ctx: Context, end: int) -> int:
    """The start of the per-minute data to use: 28 days back, or where it begins (it is
    kept for ``retention_days``, 7 to 365), so the base rates are of the period recorded."""
    first = ctx.store.first_sample_ts()
    return max(end - LOOKBACK, first or 0)


def _candidates(ctx: Context, since: int, end: int) -> list[pre.Candidate]:
    """Events and conditions as candidates, read once for TRD-007 and TRD-008."""
    # Kept for the hour (the monitor passes the same cache to every run): 28 days of
    # per-minute samples take seconds to read, and the statistics hardly move in an hour.
    key = f"candidates:{end // 3600}"
    if key not in ctx.cache:
        for old in [k for k in ctx.cache if k.startswith("candidates:")]:
            del ctx.cache[old]
        ctx.cache[key] = pre.event_candidates(ctx.store, since, end) + pre.condition_candidates(
            ctx.store, since, end
        )
    return ctx.cache[key]


def _percent(x: float) -> str:
    return f"{100 * x:.0f}%" if x >= 0.01 else "under 1%"


def _precursor_lines(found: list[pre.Precursor], window: int) -> list[str]:
    minutes = window // 60
    return [
        f"{p.label}: before {p.hits} of {p.targets}; any {minutes}-minute stretch has it "
        f"{_percent(p.base_rate)} of the time"
        for p in found
    ]


@rule("TRD-007", "Blue Iris crashes follow the same thing", CAT,
      thresholds={"min_crashes": 3, "min_hits": 3, "min_ratio": 3})  # fmt: skip
def crash_precursors(ctx: Context):
    """With at least ``min_crashes`` unplanned crashes in the last 28 days: kinds of event
    and conditions (Blue Iris's CPU, the graphics processor, memory, errors) seen in the 30
    minutes before at least ``min_hits`` of them and ``min_ratio`` times more often than a
    30-minute stretch holds them. STB-007 does the same for a camera's stream drops, to
    the second."""
    end = _end(ctx)
    if not end:
        return
    since = _span_start(ctx, end)
    crashes = pre.unplanned_crashes(ctx.store, since, end)
    if len(crashes) < ctx.threshold("TRD-007", "min_crashes"):
        return
    cands = _candidates(ctx, since, end)
    found = [
        p
        for p in pre.compare(crashes, cands, pre.CRASH_WINDOW, since, end)
        if p.hits >= ctx.threshold("TRD-007", "min_hits")
        and p.ratio >= ctx.threshold("TRD-007", "min_ratio")
    ][:3]
    if not found:
        return
    best = found[0]
    yield make(
        "TRD-007",
        Severity.LOW,
        f"{best.hits} of the last {best.targets} Blue Iris crashes came within 30 minutes "
        f"after {best.label}, which a 30-minute stretch has only {_percent(best.base_rate)} "
        "of the time. This is timing, not proof of cause.",
        evidence=_precursor_lines(found, pre.CRASH_WINDOW)
        + [f"{len(crashes)} unplanned crashes in the last {LOOKBACK // DAY} days"],
        fix=[
            "Look at what that is: the dashboard's timeline shows it next to each crash, "
            "and the crash pages show the half hour before.",
            "STB-001 and STB-002 say how often it crashes and whether at the same place.",
        ],
        subject="before crashes",
    )


BURST_ADVICE = {
    "link_loss": "The camera's own link: check its cable, switch port or Wi-Fi signal "
    "(NET-003, TRD-002).",
    "port_down": "The camera itself stopped answering: check its power and its own web page.",
    "other_cameras": "Several cameras drop together: look at the switch, the access point "
    "or the PC's network connection they share, and NET-007 for the hours.",
    "cpu_pct_high": "Blue Iris itself is busy: lower the load (frame rates, AI, decoding on "
    "the GPU) or see the CPU graph on the dashboard.",
}


@rule("TRD-008", "A camera's stream-loss bursts follow the same thing", CAT,
      thresholds={"min_bursts": 5, "min_hits": 4, "min_share_pct": 50, "min_ratio": 3})  # fmt: skip
def burst_precursors(ctx: Context):
    """A burst is 3 or more stream losses on one camera, each within 10 minutes of the one
    before. For a camera with at least ``min_bursts`` in the last 28 days: what was seen
    in the 10 minutes before them, from its own link (packet loss, its stream port),
    other cameras losing their streams, errors, Blue Iris's CPU and the GPU. Reported when
    it came before at least ``min_share_pct`` of the bursts and ``min_ratio`` times more
    often than a 10-minute stretch holds it."""
    end = _end(ctx)
    if not end or not ctx.bi:
        return
    since = _span_start(ctx, end)
    losses: dict[str, list[int]] = {}
    for e in ctx.store.events("stream_loss", since=since, until=end + 1):
        losses.setdefault(e.subject_key, []).append(e.ts)
    shared: list[pre.Candidate] | None = None  # loaded once, for the first camera that needs it
    for cam in ctx.bi.cameras:
        key = f"camera:{cam.short_name.lower()}"
        bursts = pre.burst_starts(losses.get(key, []))
        if not cam.enabled or len(bursts) < ctx.threshold("TRD-008", "min_bursts"):
            continue
        if shared is None:
            # Other cameras' losses are their own candidate (with this camera left out).
            shared = [c for c in _candidates(ctx, since, end) if c.name != "stream_loss"]
        cands = [*shared, *pre.link_candidates(ctx.store, key, since, end)]
        others = pre.other_camera_losses(ctx.store, key, since, end)
        if others:
            cands.append(others)
        need = ctx.threshold("TRD-008", "min_share_pct") / 100
        found = [
            p
            for p in pre.compare(bursts, cands, pre.BURST_WINDOW, since, end)
            if p.hits >= ctx.threshold("TRD-008", "min_hits")
            and p.before_rate >= need
            and p.ratio >= ctx.threshold("TRD-008", "min_ratio")
        ][:3]
        if not found:
            continue
        best = found[0]
        yield make(
            "TRD-008",
            Severity.LOW,
            f"{cam.name}'s stream-loss bursts follow the same thing: {best.hits} of its "
            f"{best.targets} bursts in the last {LOOKBACK // DAY} days came within 10 "
            f"minutes after {best.label}, which a 10-minute stretch has only "
            f"{_percent(best.base_rate)} of the time. This is timing, not proof of cause.",
            evidence=_precursor_lines(found, pre.BURST_WINDOW)
            + ["A burst is 3 or more stream losses, each within 10 minutes of the last"],
            fix=[
                BURST_ADVICE.get(
                    best.name,
                    "Look at what that is on the dashboard's timeline, around the bursts.",
                ),
                "NET-001 shows how often the camera drops; NET-007 whether at certain hours.",
            ],
            subject=cam.name,
            subject_key=key,
        )
