"""What tends to come before a crash or a burst of stream losses (0.6).

For each target time (a crash, the start of a burst) and each candidate (a kind of event,
or a condition such as Blue Iris's CPU being unusually high), the question is how many
targets had the candidate in the WINDOW seconds before them, against how often a window of
that length holds the candidate at any time. A candidate that is seen before most
targets and is rare otherwise is worth a look. It is timing, not proof of cause, and
with few targets it means little: the checks (rules/trends.py) ask for at least 3 hits.

The base rate is exact, not sampled: the share of the period in which the WINDOW before
that moment would hold a mark, from the union of the marks' windows.
"""

from __future__ import annotations

from bisect import bisect_left
from dataclasses import dataclass

CRASH_WINDOW = 1800  # the 30 minutes before a crash
BURST_WINDOW = 600  # the 10 minutes before a burst of stream losses
BURST_GAP = 600  # losses further apart than this are different bursts
BURST_MIN = 3  # losses in a burst
PLANNED_NEAR = 300  # a crash this close to a planned Windows shutdown is not unplanned

EVENT_LABELS = {
    "ai_error": "AI errors",
    "decoder_issue": "decoder problems",
    "db_issue": "database errors",
    "display_reset": "graphics driver resets",
    "hardware_error": "hardware errors",
    "hardware_corrected": "corrected hardware errors",
    "low_memory": "low memory warnings",
    "web_unreachable": "Blue Iris's web server not answering",
    "profile_changed": "a Blue Iris profile change",
    "disk_error": "disk errors",
    "clock_jump": "a clock change",
    "camera_down": "a camera going offline",
    "stream_loss": "stream losses",
}
SPLIT_BY_KIND = {"ai_error", "decoder_issue", "db_issue"}  # "AI errors: detection failed"

# (source, metric, subject, label, lowest value that counts): a condition is "unusually high"
# at the series' own 99th percentile, but never below the floor.
CONDITIONS = (
    ("perf", "cpu_pct", "process:blueiris", "Blue Iris's CPU unusually high", 40.0),
    ("perf", "gpu_3d_pct", "process:blueiris", "the graphics processor unusually busy", 50.0),
    (
        "perf",
        "gpu_decode_pct",
        "process:blueiris",
        "video decoding on the GPU unusually busy",
        50.0,
    ),
    ("perf", "commit_pct", "system:memory", "committed memory unusually high", 85.0),
)


@dataclass
class Candidate:
    name: str
    label: str
    marks: list[int]  # sorted times (UTC seconds)


@dataclass(frozen=True)
class Precursor:
    name: str
    label: str
    hits: int  # targets with the candidate in the window before them
    targets: int
    before_rate: float  # hits / targets
    base_rate: float  # share of the period whose window before holds the candidate
    ratio: float


def burst_starts(times: list[int], gap: int = BURST_GAP, min_n: int = BURST_MIN) -> list[int]:
    """When each burst began: runs of at least ``min_n`` losses, each within ``gap`` of
    the one before."""
    out, run = [], []
    for t in sorted(times):
        if run and t - run[-1] > gap:
            if len(run) >= min_n:
                out.append(run[0])
            run = []
        run.append(t)
    if len(run) >= min_n:
        out.append(run[0])
    return out


def covered_share(marks: list[int], window: int, start: int, end: int) -> float:
    """Share of [start, end) at which the ``window`` seconds before holds a mark."""
    if end <= start:
        return 0.0
    total, last = 0, start
    for m in sorted(marks):
        lo, hi = (
            max(m + 1, last, start),
            min(m + window + 1, end),
        )  # a mark at m is in (m, m+window]
        if hi > lo:
            total += hi - lo
        last = max(last, hi)
    return total / (end - start)


def compare(
    targets: list[int], candidates: list[Candidate], window: int, start: int, end: int
) -> list[Precursor]:
    """Every candidate seen before at least one target, best first (ratio, then hits)."""
    out = []
    if not targets:
        return out
    for c in candidates:
        marks = sorted(c.marks)
        hits = sum(1 for t in targets if bisect_left(marks, t) - bisect_left(marks, t - window) > 0)
        if not hits:
            continue
        base = covered_share(marks, window, start, end)
        before = hits / len(targets)
        floor = 1 / (2 * max(end - start, 1) / window)  # about half a window's worth
        out.append(Precursor(c.name, c.label, hits, len(targets), before, base,
                             before / max(base, floor)))  # fmt: skip
    out.sort(key=lambda p: (-p.ratio, -p.hits, p.name))
    return out


def event_candidates(
    store, since: int, until: int, skip_subject: str | None = None
) -> list[Candidate]:
    """Marks for each kind of event in EVENT_LABELS (ai_error and the like by their own
    ``kind``). ``skip_subject``: leave out events about that subject (a camera's own
    losses are the target, not a precursor)."""
    out: dict[str, Candidate] = {}
    for kind, label in EVENT_LABELS.items():
        for e in store.events(kind, since=since, until=until):
            if skip_subject and e.subject_key == skip_subject:
                continue
            name, text = kind, label
            if kind in SPLIT_BY_KIND:
                sub = str((e.data or {}).get("kind") or "")
                if sub:
                    name, text = f"{kind}:{sub}", f"{label} ({sub.replace('_', ' ')})"
            c = out.setdefault(name, Candidate(name, text, []))
            c.marks.append(e.ts)
    return list(out.values())


def condition_candidates(store, since: int, until: int) -> list[Candidate]:
    """Minutes in which a condition held, from the per-minute samples."""
    out = []
    for source, metric, subject, label, floor in CONDITIONS:
        rows = [
            (s.ts, s.value)
            for s in store.samples(metric, subject, since, until, source=source)
            if s.value is not None
        ]
        if len(rows) < 60:
            continue
        values = sorted(v for _, v in rows)
        limit = max(floor, values[int(0.99 * (len(values) - 1))])
        marks = [t for t, v in rows if v >= limit]
        if marks:
            out.append(Candidate(f"{metric}_high", label, marks))
    return out


def link_candidates(store, camera: str, since: int, until: int) -> list[Candidate]:
    """Marks from the camera's own link: minutes with packet loss, minutes when its stream
    port did not answer."""
    out = []
    loss = [s.ts for s in store.samples("loss_pct", camera, since, until, source="ping")
            if s.value is not None and s.value >= 10.0]  # fmt: skip
    if loss:
        out.append(Candidate("link_loss", "packet loss on the camera's own link", loss))
    port = [s.ts for s in store.samples("port_ok_pct", camera, since, until, source="port")
            if s.value is not None and s.value < 100.0]  # fmt: skip
    if port:
        out.append(Candidate("port_down", "the camera's stream port not answering", port))
    return out


def unplanned_crashes(store, since: int, until: int) -> list[int]:
    return [
        e.ts
        for e in store.events("crash", since=since, until=until)
        if not store.events("planned_shutdown", e.ts - PLANNED_NEAR, e.ts + PLANNED_NEAR + 1)
    ]


def other_camera_losses(store, camera: str, since: int, until: int) -> Candidate | None:
    marks = [e.ts for e in store.events("stream_loss", since=since, until=until)
             if e.subject_key != camera]  # fmt: skip
    return (
        Candidate("other_cameras", "other cameras losing their streams", marks) if marks else None
    )
