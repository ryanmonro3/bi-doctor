"""Civil dawn and dusk (sun 6 degrees below the horizon), standard library only.

Uses the NOAA solar position approximation; accurate to a couple of minutes
outside the polar regions, which is plenty for "was this during daylight?".
"""

from __future__ import annotations

import math
from datetime import UTC, date, datetime, timedelta, timezone
from functools import lru_cache

CIVIL = -6.0


def _solar_events_utc(
    day: date, lat: float, lon: float, elevation: float
) -> tuple[float, float] | None:
    """Return (rise, set) as minutes after midnight UTC, or None at polar day/night."""
    n = day.timetuple().tm_yday
    gamma = 2 * math.pi / 365 * (n - 1)
    eqtime = 229.18 * (
        0.000075
        + 0.001868 * math.cos(gamma)
        - 0.032077 * math.sin(gamma)
        - 0.014615 * math.cos(2 * gamma)
        - 0.040849 * math.sin(2 * gamma)
    )
    decl = (
        0.006918
        - 0.399912 * math.cos(gamma)
        + 0.070257 * math.sin(gamma)
        - 0.006758 * math.cos(2 * gamma)
        + 0.000907 * math.sin(2 * gamma)
        - 0.002697 * math.cos(3 * gamma)
        + 0.00148 * math.sin(3 * gamma)
    )
    phi = math.radians(lat)
    zenith = math.radians(90.0 - elevation)
    cos_ha = (math.cos(zenith) - math.sin(phi) * math.sin(decl)) / (math.cos(phi) * math.cos(decl))
    if cos_ha > 1 or cos_ha < -1:
        return None
    ha = math.degrees(math.acos(cos_ha))
    noon = 720 - 4 * lon - eqtime
    return noon - 4 * ha, noon + 4 * ha


@lru_cache(maxsize=4096)
def civil_twilight(
    day: date, lat: float, lon: float, tz: timezone
) -> tuple[datetime, datetime] | None:
    """Civil dawn and dusk for ``day`` in the given fixed-offset time zone."""
    ev = _solar_events_utc(day, lat, lon, CIVIL)
    if ev is None:
        return None
    midnight = datetime(day.year, day.month, day.day, tzinfo=UTC)
    dawn = (midnight + timedelta(minutes=ev[0])).astimezone(tz)
    dusk = (midnight + timedelta(minutes=ev[1])).astimezone(tz)
    return dawn, dusk


def is_daylight(when: datetime, lat: float, lon: float) -> bool:
    """``when`` must be timezone-aware."""
    tz = when.tzinfo
    offset = tz.utcoffset(when) if tz else None
    fixed = timezone(offset) if offset is not None else UTC
    local = when.astimezone(fixed)
    tw = civil_twilight(local.date(), lat, lon, fixed)
    if tw is None:
        # Polar day in summer, polar night in winter (northern hemisphere view).
        return (local.month in (4, 5, 6, 7, 8, 9)) == (lat > 0)
    return tw[0] <= local <= tw[1]


def daylight_fraction(day: date, lat: float, lon: float, tz: timezone) -> float:
    tw = civil_twilight(day, lat, lon, tz)
    if tw is None:
        return 1.0 if (day.month in (4, 5, 6, 7, 8, 9)) == (lat > 0) else 0.0
    return (tw[1] - tw[0]).total_seconds() / 86400
