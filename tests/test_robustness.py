"""Every check must cope with missing, failed or oddly shaped data without crashing.

A crashing check is caught by the engine and listed as a rule error. These tests
require zero rule errors, so a check that only works on "normal" data fails here.
"""

from datetime import UTC, datetime

import pytest

from bidoctor.analysis.logsummary import summarize
from bidoctor.api.snapshot import ApiSnapshot, CameraState
from bidoctor.core.config import Config
from bidoctor.core.probe import ProbeResult
from bidoctor.discovery import events, model
from bidoctor.rules.engine import Context, iter_rules, run_rules

SECTIONS = [
    "os", "power", "defender", "firewall_rules", "firewall_profiles", "network_profiles",
    "listening",
    "adapters", "gateway", "timezone", "pagefile", "local_dumps", "volumes",
    "physical_disks", "gpus", "system_drive",
]  # fmt: skip


def bi_tree(cameras=None, server=None, folders=None, options=None):
    return model.from_tree(
        {
            "values": {"version": 100665617},
            "keys": {
                "Cameras": {"values": {}, "keys": cameras or {}},
                "Options": {"values": options or {}, "keys": {}},
                "server": {"values": server or {}, "keys": {}},
                "clips": {"values": {}, "keys": {"folders": {"values": {}, "keys": folders or {}}}},
            },
        }
    )


ODD_CAMERA = {
    # Enabled, but almost everything else missing or nonsense.
    "odd": {"values": {"enabled": 1, "interval": 0, "mainxres": "x", "ip": ""}, "keys": {}},
    "half": {"values": {"enabled": "1", "ip": "192.0.2.9", "ip_port2": "abc"}, "keys": {}},
}
ODD_FOLDERS = {"0": {"values": {"name": "New", "limitsize": 1}, "keys": {}}}
EMPTY_HISTORY = events.History([], [], [], [], None, None)


def odd_sysinfo(value):
    return {name: value for name in SECTIONS}


CASES = {
    "nothing at all": Context(),
    "Blue Iris with no cameras": Context(bi=bi_tree()),
    "cameras with missing settings": Context(
        bi=bi_tree(ODD_CAMERA, server={"enable": 1}, folders=ODD_FOLDERS)
    ),
    "every Windows section failed": Context(bi=bi_tree(), sysinfo=odd_sysinfo({"error": "x"})),
    "every Windows section None": Context(bi=bi_tree(), sysinfo=odd_sysinfo(None)),
    "every Windows section a string": Context(bi=bi_tree(), sysinfo=odd_sysinfo("x")),
    "every Windows section a list": Context(bi=bi_tree(), sysinfo=odd_sysinfo(["x", 1])),
    "every Windows section a dict": Context(bi=bi_tree(), sysinfo=odd_sysinfo({"a": 1})),
    "lists of non-dicts": Context(
        sysinfo={"volumes": [None, 3], "listening": ["x"], "firewall_rules": [1]}
    ),
    "empty log and history": Context(
        bi=bi_tree(ODD_CAMERA), logs=summarize([]), history=EMPTY_HISTORY
    ),
    "probes that sent nothing": Context(
        probes=[ProbeResult("a", "192.0.2.1", None), ProbeResult("Router", "192.0.2.2", 80)]
    ),
    "API answered with no cameras": Context(bi=bi_tree(ODD_CAMERA), api=ApiSnapshot(ok=True)),
    "API camera unknown to the registry": Context(
        bi=bi_tree(),
        api=ApiSnapshot(
            ok=True,
            cameras=[CameraState("ghost", "Ghost", True, None, None, None, None, None, None)],
        ),
    ),
    "API failed": Context(api=ApiSnapshot(ok=False)),
    "config tags for cameras that do not exist": Context(
        bi=bi_tree(), config=Config(connections={"gone": "wifi"})
    ),
    "fixed time, nothing else": Context(now=datetime(2026, 11, 1, tzinfo=UTC)),
}


@pytest.mark.parametrize("name", list(CASES))
def test_no_rule_crashes(name):
    findings, errors = run_rules(CASES[name])
    assert errors == [], [f"{e.rule_id}: {e.error}" for e in errors]
    for f in findings:  # whatever is reported must be complete
        assert f.title and f.summary and f.rule_id


def test_all_rules_were_exercised():
    # Guard against the test silently covering fewer rules after a refactor.
    assert len(list(iter_rules())) >= 32
