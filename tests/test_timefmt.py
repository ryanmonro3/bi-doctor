"""The clock setting: times shown on a 24-hour or a 12-hour clock."""

import json
from datetime import datetime

from bidoctor.cli.main import _configure_clock
from bidoctor.core import config, timefmt
from bidoctor.core.paths import Paths
from test_net007 import DAY_BLOCK, logs, losses, run

T = datetime(2026, 12, 7, 14, 5, 9)
MIDNIGHT = datetime(2026, 12, 7, 0, 30)
NOON = datetime(2026, 12, 7, 12, 0)


def test_24_hours_is_the_default():
    assert timefmt.current() == "24h"
    assert timefmt.clock(T) == "14:05"
    assert timefmt.clock(T, seconds=True) == "14:05:09"
    assert timefmt.stamp(MIDNIGHT) == "2026-12-07 00:30"
    assert [timefmt.hour(h) for h in (0, 6, 23, 24)] == ["00:00", "06:00", "23:00", "00:00"]


def test_12_hours():
    timefmt.configure("12h")
    assert timefmt.clock(T) == "2:05 PM"
    assert timefmt.clock(T, seconds=True) == "2:05:09 PM"
    assert timefmt.clock(MIDNIGHT) == "12:30 AM"
    assert timefmt.clock(NOON) == "12:00 PM"
    assert timefmt.stamp(T) == "2026-12-07 2:05 PM"
    assert [timefmt.hour(h) for h in (0, 6, 12, 23, 24)] == [
        "12 AM",
        "6 AM",
        "12 PM",
        "11 PM",
        "12 AM",
    ]


def test_unknown_values_mean_24_hours():
    for value in (None, "", "12", "am/pm"):
        timefmt.configure("12h")
        timefmt.configure(value)
        assert timefmt.current() == "24h"


def test_the_setting_is_saved_and_read_back(tmp_path):
    paths = Paths(tmp_path)
    assert config.load(paths).clock == "24h"
    config.save(config.Config(clock="12h"), paths)
    assert json.loads(config.config_path(paths).read_text("utf-8"))["clock"] == "12h"
    assert config.load(paths).clock == "12h"
    assert config.Config.from_dict({"clock": "13h"}).clock == "24h"


def test_start_up_applies_the_setting(monkeypatch, tmp_path):
    paths = Paths(tmp_path)
    monkeypatch.setenv("BIDOCTOR_HOME", str(tmp_path))
    config.save(config.Config(clock="12h"), paths)
    _configure_clock()
    assert timefmt.current() == "12h"
    config.config_path(paths).write_text("{broken", "utf-8")
    _configure_clock()
    assert timefmt.current() == "24h"


def test_findings_use_the_chosen_clock():
    timefmt.configure("12h")
    (f,) = run(logs(gate=losses({**DAY_BLOCK, 1: 4, 3: 5, 20: 0}))).values()
    assert "between 6 AM and 5 PM, and at 1 AM and 3 AM" in f.summary
    assert "Hours well above the rest of the day: 1 AM, 3 AM" in f.evidence
