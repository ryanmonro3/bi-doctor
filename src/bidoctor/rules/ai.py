"""Rules about Blue Iris's built-in AI, from the Blue Iris log.

Only the local AI is covered. The registry's ``AI\\deepstack_*`` values belong to an
old remote AI server setting and are never used or shown.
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
    items = recent_items(ctx, ctx.logs.ai_errors)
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
