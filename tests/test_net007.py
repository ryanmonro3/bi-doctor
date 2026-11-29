"""NET-007: stream losses that cluster at certain times of day, and the shape they take."""

from datetime import datetime, timedelta, timezone

from bidoctor.analysis.logsummary import CameraSignal, LogSummary
from bidoctor.core.config import Config, Location, RuleSetting
from bidoctor.core.scan import rule_config_notes
from bidoctor.rules.coverage import RULE_INPUTS
from bidoctor.rules.engine import Context, iter_rules, run_rules

EST = timezone(timedelta(hours=-5))
NEW_YORK = Location(40.7, -74.0)  # mid-November: civil dawn about 06:10, dusk about 17:05
START = datetime(2026, 11, 1)


def losses(hours: dict[int, int], days: int = 28, start: datetime = START) -> list[datetime]:
    """``hours[h]`` losses in local hour h on each of ``days`` days."""
    out = []
    for d in range(days):
        for h, n in hours.items():
            out += [start + timedelta(days=d, hours=h, minutes=2 * i) for i in range(n)]
    return out


def logs(**cams: list[datetime]) -> LogSummary:
    sig = {name: CameraSignal(name, losses=sorted(ts)) for name, ts in cams.items()}
    every = [t for ts in cams.values() for t in ts]
    return LogSummary(first=min(every), last=max(every) + timedelta(hours=1), signal=sig)


def run(summary: LogSummary, location=NEW_YORK, rules=None):
    cfg = Config(location=location, rules=rules or {})
    found, errors = run_rules(Context(logs=summary, config=cfg, tz=EST), only=["NET-007"])
    assert not errors
    return {f.subject: f for f in found}


DAY_BLOCK = {h: 3 for h in range(6, 17)}  # 06:00 to 17:00, about dawn to dusk


def test_a_daylight_block_with_spikes_at_night():
    (f,) = run(logs(gate=losses({**DAY_BLOCK, 1: 4, 3: 5, 20: 0}))).values()
    assert "between 06:00 and 17:00, and at 01:00 and 03:00" in f.summary
    assert "follow daylight" in f.summary
    assert "Hours well above the rest of the day: 01:00, 03:00" in f.evidence
    assert any("Civil dawn about 06:" in e for e in f.evidence)
    text = " ".join(f.fix)
    assert "bitrate" in text and "automatic reboot" in text
    assert (
        f.severity.label == "medium" and f.key == "NET-007@item:gate"
    )  # no Blue Iris cameras in this test


def test_a_block_at_set_hours_points_to_a_schedule():
    (f,) = run(logs(pool=losses({h: 4 for h in range(9, 14)}))).values()
    assert "between 09:00 and 14:00" in f.summary
    assert "start and stop at about the same times every day, not with daylight" in f.summary
    assert "schedule" in f.summary
    text = " ".join(f.fix)
    assert "timer" in text and "bitrate" not in text


def test_evening_and_past_midnight_blocks():
    (f,) = run(logs(a=losses({h: 3 for h in range(18, 23)}))).values()
    assert "between 18:00 and 23:00" in f.summary
    wrap = {22: 3, 23: 3, 0: 3, 1: 3, 2: 3, 3: 3}
    (f,) = run(logs(a=losses(wrap))).values()
    assert "between 22:00 and 04:00" in f.summary


def test_one_quiet_hour_does_not_split_a_block_but_two_spikes_stay_apart():
    # 11:00 dips but stays above the quiet hours; 02:00, between the spikes, is as quiet as
    # the rest of the night (one loss every few days).
    block = {**DAY_BLOCK, 11: 1, 1: 4, 3: 4}
    night = [START + timedelta(days=d, hours=h) for d in range(0, 28, 4) for h in (0, 2, 4, 5, 20)]
    (f,) = run(logs(a=losses(block) + night)).values()
    assert "between 06:00 and 17:00" in f.summary and "at 01:00 and 03:00" in f.summary


def test_losses_spread_over_the_day_are_not_a_pattern():
    assert run(logs(a=losses({h: 2 for h in range(24)}))) == {}


def test_one_bad_day_is_not_a_daily_pattern():
    bad = losses({10: 60}, days=1)
    rest = [START + timedelta(days=d, hours=h) for d, h in ((1, 2), (2, 8), (3, 14), (4, 19),
                                                            (5, 22), (6, 5))]  # fmt: skip
    assert run(logs(a=bad + rest)) == {}


def test_too_few_losses_or_days():
    assert run(logs(a=losses({10: 1}, days=20))) == {}  # 20 losses: under min_losses
    assert run(logs(a=losses({10: 10}, days=3))) == {}  # 3 days: under min_days


def test_without_a_location_both_explanations_are_offered():
    (f,) = run(logs(a=losses(DAY_BLOCK)), location=None).values()
    assert "daylight or something on a schedule could explain it" in f.summary
    assert any("Location not set" in e for e in f.evidence)
    text = " ".join(f.fix)
    assert "bitrate" in text and "timer" in text


def test_cameras_with_the_same_hours_are_named():
    found = run(
        logs(
            a=losses(DAY_BLOCK),
            b=losses({h: 2 for h in range(7, 16)}),
            c=losses({h: 3 for h in range(19, 24)}),
        )
    )
    assert "b show the same hours" in found["a"].summary
    assert "Same hours: a" in found["b"].evidence
    assert "same hours" not in found["c"].summary.lower()
    assert found["a"].fix[0].startswith("Several cameras share these hours")


def test_a_clock_change_keeps_the_block_in_the_same_clock_hours():
    # Log times are local clock times: a camera that drops from 09:00 to 12:00 every day
    # keeps doing so in the log across the end of daylight saving (1 November 2026).
    start = datetime(2026, 10, 18)
    (f,) = run(logs(a=losses({9: 2, 10: 2, 11: 2}, start=start))).values()
    assert "between 09:00 and 12:00" in f.summary
    assert "The pattern held on 28 of 28 days with losses" in f.evidence


def test_thresholds_can_be_changed():
    summary = logs(a=losses(DAY_BLOCK))
    assert run(summary)
    assert run(summary, rules={"NET-007": RuleSetting(thresholds={"min_losses": 5000})}) == {}
    assert run(summary, rules={"NET-007": RuleSetting(thresholds={"max_busy_hours": 6})}) == {}


def test_net002_is_retired_and_replaced():
    ids = {r.rule_id for r in iter_rules()}
    assert "NET-007" in ids and "NET-002" not in ids
    assert RULE_INPUTS["NET-007"] == ("logs", "camera_log") and "NET-002" not in RULE_INPUTS
    cfg = Config(rules={"NET-002@camera:gate": RuleSetting(enabled=False)})
    (note,) = rule_config_notes(cfg)
    assert "NET-002 was replaced by NET-007" in note
