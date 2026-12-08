"""How times are shown to people: a 24-hour or a 12-hour clock (the ``clock`` setting in
config.json). Machine-readable files (JSON, folder names, logs) keep fixed formats.

``configure`` is called once at start-up from the settings; everything that shows a time
uses the functions here, so the choice applies everywhere at once.
"""

from __future__ import annotations

from datetime import datetime

CLOCKS = ("24h", "12h")
_clock = "24h"


def configure(clock: str | None) -> None:
    """Use this clock from now on; anything else than "12h" means 24 hours."""
    global _clock
    _clock = clock if clock in CLOCKS else "24h"


def current() -> str:
    return _clock


def clock(t: datetime, seconds: bool = False) -> str:
    """ "14:05" or "2:05 PM" (with seconds: "14:05:09" or "2:05:09 PM")."""
    if _clock == "12h":
        h = t.hour % 12 or 12
        s = f":{t.second:02d}" if seconds else ""
        return f"{h}:{t.minute:02d}{s} {'AM' if t.hour < 12 else 'PM'}"
    return f"{t:%H:%M:%S}" if seconds else f"{t:%H:%M}"


def stamp(t: datetime, seconds: bool = False) -> str:
    """ "2026-12-07 14:05" or "2026-12-07 2:05 PM"."""
    return f"{t:%Y-%m-%d} {clock(t, seconds)}"


def hour(h: int) -> str:
    """An hour of the day: "06:00" or "6 AM"."""
    h %= 24
    if _clock == "12h":
        return f"{h % 12 or 12} {'AM' if h < 12 else 'PM'}"
    return f"{h:02d}:00"
