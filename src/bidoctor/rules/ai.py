"""Rules about Blue Iris's AI, from the Blue Iris log.

AI-001 to AI-003 read the AI's own lines; AI-004 the lines about an AI server that does
not respond (a separate server such as CodeProject.AI). The registry's
``AI\\deepstack_*`` values stay set after a move to the built-in AI (seen on the test PC),
so they do not tell which one is in use; they are never used or shown.
"""

from __future__ import annotations

from datetime import timedelta
from statistics import median

from bidoctor.rules.engine import Context, Severity, make, rule
from bidoctor.rules.helpers import count_by, plural, recent_items, span_line

CAT = "AI"

AI_ERROR_LABELS = {
    "model_failed": "A model failed to load",
    "detection_failed": "A detection failed",
    "not_responding": "The AI did not respond",
    "error": "AI error",
}


def _ai_setup(ctx: Context) -> list[str]:
    """Model and GPU of the built-in AI, from the registry (never the deepstack_* values)."""
    ai = ctx.bi.ai if ctx.bi else {}
    model, gpu = ai.get("primarymodel"), ai.get("gpuname")
    if model and gpu:
        return [f"Model {model} on {gpu}"]
    if model or gpu:
        return [f"Model {model}" if model else f"GPU {gpu}"]
    return []


def _pct(values: list[int], p: float) -> int:
    s = sorted(values)
    return s[min(len(s) - 1, round(p / 100 * (len(s) - 1)))]


@rule(
    "AI-001",
    "AI is slow to check alerts",
    CAT,
    thresholds={"median_ms": 2000, "min_checks": 20},
)
def slow_ai(ctx: Context):
    if not ctx.logs:
        return
    limit = ctx.threshold("AI-001", "median_ms")
    for log_name, checks in sorted(ctx.logs.ai_checks.items()):
        recent = recent_items(ctx, checks)
        if len(recent) < ctx.threshold("AI-001", "min_checks"):
            continue
        ms = [c.ms for c in recent]
        med = median(ms)
        if med <= limit:
            continue
        cam = ctx.camera_for_log_name(log_name)
        name = cam.name if cam else log_name
        found = [c.ms for c in recent if c.found]
        empty = [c.ms for c in recent if not c.found]
        ev = [
            f"{len(ms)} AI checks in the last 30 days: median {med / 1000:.1f} s, "
            f"90th percentile {_pct(ms, 90) / 1000:.1f} s, slowest {max(ms) / 1000:.1f} s"
        ]
        if found and empty:
            ev.append(
                f"Something found: median {median(found) / 1000:.1f} s; nothing found: "
                f"median {median(empty) / 1000:.1f} s"
            )
        yield make(
            "AI-001",
            Severity.MEDIUM if med > 2 * limit else Severity.LOW,
            f"Blue Iris's AI takes {med / 1000:.1f} seconds (median) to check {name}'s "
            "alerts. Slow checks delay alerts and push notifications.",
            evidence=ev + _ai_setup(ctx),
            fix=[
                "Limit AI to the objects and zones you need for this camera (the camera's "
                "AI settings in Blue Iris).",
                "A smaller AI model is faster, especially on built-in graphics; the model is "
                "chosen in Blue Iris's AI settings.",
                "Check whether the PC is busy when checks are slow (Blue Iris CPU use, other "
                "programs).",
            ],
            subject=name,
        )


@rule("AI-002", "Blue Iris's AI reported errors", CAT)
def ai_errors(ctx: Context):
    if not ctx.logs or not ctx.logs.last:
        return
    # An AI that did not respond is AI-004's.
    items = [i for i in recent_items(ctx, ctx.logs.ai_errors) if i.kind != "not_responding"]
    if not items:
        return
    ongoing = ctx.logs.last - items[-1].time <= timedelta(days=1)
    yield make(
        "AI-002",
        Severity.MEDIUM if ongoing else Severity.LOW,
        f"Blue Iris logged {plural(len(items), 'AI error')} in the last 30 days"
        + (", the latest within the last day." if ongoing else "."),
        evidence=count_by(items, AI_ERROR_LABELS) + [span_line(items)] + _ai_setup(ctx),
        fix=[
            "If a model failed to load, check that its file is in Blue Iris's AI models "
            "folder, or choose another model in Blue Iris's AI settings.",
            "Detection errors that repeat often point to the AI runtime or the graphics "
            "driver: update Blue Iris and the graphics driver.",
        ],
    )


@rule("AI-003", "Blue Iris's AI lost the graphics processor", CAT)
def ai_lost_gpu(ctx: Context):
    """The built-in AI uses the graphics processor; when the driver fails ("GPU lost") it
    falls back to the processor until Blue Iris restarts, and AI checks get slow. Seen on
    the test PC (Intel UHD 630, Blue Iris 6.1.6, November 2026)."""
    if not ctx.logs:
        return
    items = recent_items(ctx, ctx.logs.ai_gpu)
    lost = [i for i in items if i.kind == "gpu_lost"]
    fallback = [i for i in items if i.kind == "cpu_fallback"]
    if not lost and not fallback:
        return
    last = items[-1]
    starts_after = [t for t in ctx.logs.starts if t > last.time]
    on_cpu = last.kind == "cpu_fallback" and not starts_after
    gpu = next((i.obj for i in reversed(items) if i.obj and i.obj != "CPU"), "")
    yield make(
        "AI-003",
        Severity.MEDIUM if on_cpu else Severity.LOW,
        "Blue Iris's AI lost the graphics processor"
        + (f" ({gpu})" if gpu else "")
        + f" {plural(len(lost), 'time') if lost else ''} in the last 30 days and fell back to the "
        "processor"
        + (
            ", and it has not started again since: AI checks are slower and the processor "
            "busier until Blue Iris restarts."
            if on_cpu
            else "; Blue Iris has restarted since."
        ),  # fmt: skip
        evidence=[
            f"GPU lost: {len(lost)}; fell back to the processor: {len(fallback)}",
            f"Last: {last.time:%Y-%m-%d %H:%M}",
            "Blue Iris log lines from its AI ('GPU lost', 'unavailable, using CPU')",
        ],
        fix=[
            "Restart Blue Iris (or Windows) to give the AI the graphics processor back.",
            "Update the graphics driver from the PC or chip maker; a driver 'internal error' "
            "is the usual cause.",
            "If it keeps happening, compare AI times on the dashboard (AI section) and see AI-001.",
        ],
        subject=gpu or None,
    )


@rule("AI-004", "Blue Iris's AI server did not respond", CAT)
def ai_server_not_responding(ctx: Context):
    """Blue Iris logs "AI: not responding" on a camera when its AI did not answer, which
    usually means a separate AI server (CodeProject.AI) is stopped, restarting or
    overloaded. Seen on the test PC in July 2026, with CodeProject.AI."""
    if not ctx.logs or not ctx.logs.last:
        return
    items = [i for i in recent_items(ctx, ctx.logs.ai_errors) if i.kind == "not_responding"]
    if not items:
        return
    start = ctx.logs.last - timedelta(days=30)
    online = [(t, n) for t, n in ctx.logs.ai_servers if t >= start]
    name = (online or ctx.logs.ai_servers or [(None, "")])[-1][1]
    ongoing = ctx.logs.last - items[-1].time <= timedelta(days=1)
    cams = sorted({(c.name if (c := ctx.camera_for_log_name(i.obj)) else i.obj) for i in items})
    ev = [span_line(items), "Cameras: " + ", ".join(cams)]
    if online:
        ev.append(f"{name} came online {plural(len(online), 'time')} in the last 30 days "
                  "(each start or restart of the server)")  # fmt: skip
    yield make(
        "AI-004",
        Severity.MEDIUM if ongoing else Severity.LOW,
        f"Blue Iris's AI{f' server ({name})' if name else ''} did not respond "
        f"{plural(len(items), 'time')} in the last 30 days"
        + (", the latest within the last day" if ongoing else "")
        + ". Alerts from those moments were not checked by AI.",
        evidence=ev,
        fix=[
            "If Blue Iris uses a separate AI server (such as CodeProject.AI), check that it "
            "is running, and look at its own log for errors; restart it.",
            "Check the AI server's address and port in Blue Iris's AI settings.",
            "If AI checks are also slow (AI-001), the server may be overloaded: use a "
            "smaller model, or AI on fewer cameras.",
        ],
        subject=name or None,
    )
