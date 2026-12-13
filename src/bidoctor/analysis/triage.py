"""Summary lines at the top of the scan and daily reports: where the stream losses are.

These replace NET-006 (a finding that compared Wi-Fi and wired cameras): the comparison is
a way to read the findings, not a problem of its own.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence

WIFI_MIN = 5.0  # Wi-Fi cameras' average losses a day before the comparison is worth a line
RATIO = 5.0  # ...and this many times the wired cameras' (at least 0.2 a day)
SAME_MOMENT_S = 60  # losses this close together count as one moment
SAME_MOMENT_MIN_CAMERAS = 3
SAME_MOMENT_SHARE = 0.8  # of the enabled cameras
QUIET_AROUND_START_S = 300  # every camera reconnects when Blue Iris (or the PC) starts


def link_line(rates: Mapping[str, Sequence[float]]) -> str | None:
    """``rates``: losses a day per camera, by tag ("wifi", "wired")."""
    wifi, wired = list(rates.get("wifi") or []), list(rates.get("wired") or [])
    if not wifi or not wired:
        return None
    w, d = sum(wifi) / len(wifi), sum(wired) / len(wired)
    if w >= WIFI_MIN and w >= RATIO * max(d, 0.2):
        return (
            f"Wired cameras are stable ({d:.1f} stream losses a day on average); the losses "
            f"are on the Wi-Fi links ({w:.0f} a day): look at the access point and the "
            "cameras' signal before Blue Iris or the PC."
        )
    return None


def same_moments(
    losses: Mapping[str, Iterable[float]], cameras: int, starts: Iterable[float] = ()
) -> int:
    """How many times (nearly) every camera lost its stream within SAME_MOMENT_S.
    ``losses``: per camera, the times (seconds) of its stream losses; ``cameras``: how many
    cameras there are; ``starts``: when Blue Iris started (losses within
    QUIET_AROUND_START_S of a start are left out)."""
    starts = sorted(starts)

    def near_start(t: float) -> bool:
        return any(abs(t - s) <= QUIET_AROUND_START_S for s in starts)

    marks = sorted((t, key) for key, ts in losses.items() for t in ts if not near_start(t))
    need = max(SAME_MOMENT_MIN_CAMERAS, int(cameras * SAME_MOMENT_SHARE + 0.999))
    if cameras < SAME_MOMENT_MIN_CAMERAS:
        return 0
    count, i = 0, 0
    while i < len(marks):
        j, seen = i, set()
        while j < len(marks) and marks[j][0] - marks[i][0] <= SAME_MOMENT_S:
            seen.add(marks[j][1])
            j += 1
        if len(seen) >= need:
            count += 1
            i = j  # this moment is counted; the next starts after it
        else:
            i += 1
    return count


def same_moment_line(n: int) -> str | None:
    if not n:
        return None
    times = "once" if n == 1 else f"{n} times"
    return (
        f"Every camera lost its stream at the same moment {times}: that points at the PC "
        "or its own network connection (switch, cable, network card), not at each camera's "
        "link."
    )
