"""Daylight saving: log times are local, crash times are UTC, and a clock change
inside the 30-day window must not move events across dawn or dusk.

Uses a self-contained US Eastern zone (DST ends at 02:00 on the first Sunday of
November) so the tests do not depend on the tz database, which Windows Python
does not ship.
"""

from datetime import UTC, date, datetime, timedelta, tzinfo

from bidoctor.analysis.logsummary import CameraSignal, LogSummary, summarize
from bidoctor.core import sun
from bidoctor.discovery import events, model
from bidoctor.discovery.bilog import LogEntry
from bidoctor.rules.engine import Context, run_rules

LAT, LON = 40.7, -74.0  # a generic US East Coast point


def _first_sunday(year: int, month: int) -> date:
    d = date(year, month, 1)
    return d + timedelta(days=(6 - d.weekday()) % 7)


def _second_sunday(year: int, month: int) -> date:
    return _first_sunday(year, month) + timedelta(days=7)


class USEastern(tzinfo):
    def utcoffset(self, dt):
        return timedelta(hours=-5) + self.dst(dt)

    def dst(self, dt):
        if dt is None:
            return timedelta(0)
        start = datetime.combine(_second_sunday(dt.year, 3), datetime.min.time()) + timedelta(
            hours=2
        )
        end = datetime.combine(_first_sunday(dt.year, 11), datetime.min.time()) + timedelta(
            hours=1
        )  # 02:00 EDT = 01:00 EST: the repeated hour counts as standard time
        naive = dt.replace(tzinfo=None)
        return timedelta(hours=1) if start <= naive < end else timedelta(0)

    def tzname(self, dt):
        return "EDT" if self.dst(dt) else "EST"


EASTERN = USEastern()


def test_zone_switches_on_first_sunday_of_november_2026():
    assert _first_sunday(2026, 11) == date(2026, 11, 1)
    before = datetime(2026, 10, 31, 12, tzinfo=EASTERN)
    after = datetime(2026, 11, 2, 12, tzinfo=EASTERN)
    assert before.utcoffset() == timedelta(hours=-4)
    assert after.utcoffset() == timedelta(hours=-5)


def test_six_pm_is_day_before_the_change_and_night_after():
    # Dusk at 40.7N is about 18:30 EDT on Oct 31 and about 17:25 EST on Nov 2.
    assert sun.is_daylight(datetime(2026, 10, 31, 18, 0, tzinfo=EASTERN), LAT, LON)
    assert not sun.is_daylight(datetime(2026, 11, 2, 18, 0, tzinfo=EASTERN), LAT, LON)
    # Same instant expressed in UTC gives the same answer.
    t = datetime(2026, 10, 31, 18, 0, tzinfo=EASTERN).astimezone(UTC)
    assert sun.is_daylight(t, LAT, LON)


def test_context_attaches_the_right_offset_to_naive_log_times():
    ctx = Context(tz=EASTERN)
    assert ctx.aware(datetime(2026, 10, 25, 12)).utcoffset() == timedelta(hours=-4)
    assert ctx.aware(datetime(2026, 11, 8, 12)).utcoffset() == timedelta(hours=-5)


def _bi():
    cam = {"values": {"shortname": "cam", "enabled": 1}, "keys": {}}
    options = {"latitude": str(LAT), "longitude": str(LON)}
    return model.from_tree(
        {
            "values": {},
            "keys": {
                "Cameras": {"values": {}, "keys": {"cam": cam}},
                "Options": {"values": options, "keys": {}},
            },
        }
    )


def _losses(hour: int, minute: int = 0) -> LogSummary:
    """Two stream losses a day at the same local clock time, Oct 18 to Nov 15."""
    start = datetime(2026, 10, 18)
    entries = [LogEntry(0, start, "App", "start"), LogEntry(0, start + timedelta(28), "App", "end")]
    for d in range(28):
        for extra in (0, 1):
            t = start + timedelta(days=d, hours=hour, minutes=minute + extra)
            entries.append(LogEntry(0, t, "cam", "Signal: main stream loss"))
    return summarize(entries)


def test_daylight_rule_across_the_clock_change():
    bi = _bi()
    noon = run_rules(Context(bi=bi, logs=_losses(12), tz=EASTERN), only=["NET-002"])
    assert noon[0] and not noon[1]  # all losses at noon: daylight
    night = run_rules(Context(bi=bi, logs=_losses(22), tz=EASTERN), only=["NET-002"])
    assert not night[0] and not night[1]  # all at 22:00: night, before and after


def test_daylight_share_counts_each_side_correctly():
    # 18:00 local is daylight before Nov 1 (EDT) and dark after (EST).
    logs = _losses(18)
    ctx = Context(bi=_bi(), logs=logs, tz=EASTERN)
    sig = logs.signal["cam"]
    day = [t for t in sig.losses if sun.is_daylight(ctx.aware(t), LAT, LON)]
    assert all(t < datetime(2026, 11, 1) for t in day)
    assert len(day) == 2 * 14  # Oct 18..31


def test_crash_times_stay_in_utc():
    # A crash recorded in the event log (UTC) keeps its instant regardless of DST.
    crash = events.Crash(
        time=datetime(2026, 11, 1, 6, 30, tzinfo=UTC),
        app_version="6.0.9.17",
        module="BlueIris.exe",
        exception="c0000005",
        offset="0xd36ab2",
        process_start=None,
    )
    local = crash.time.astimezone(EASTERN)
    assert (local.hour, local.minute) == (1, 30)  # the repeated hour, standard time
    assert crash.time.utcoffset() == timedelta(0)


def test_camera_signal_is_plain_local_time():
    # Guard: the log summary keeps naive local times; Context.aware adds the zone.
    sig = CameraSignal("cam", losses=[datetime(2026, 11, 1, 1, 30)])
    assert sig.losses[0].tzinfo is None
