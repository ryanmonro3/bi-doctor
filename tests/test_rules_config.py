"""The ``rules`` section of config.json: turning checks off, muting, thresholds."""

import json
from datetime import UTC, date, datetime

import pytest

from bidoctor.cli.main import main
from bidoctor.core import config as config_mod
from bidoctor.core.config import Config, ConfigError, RuleSetting
from bidoctor.core.paths import Paths
from bidoctor.core.probe import ProbeResult
from bidoctor.core.scan import ScanResult, rule_config_notes
from bidoctor.report.findings_html import render
from bidoctor.rules.engine import REGISTRY, Context, iter_rules, run_rules

NOW = datetime(2026, 11, 22, 12, 0, tzinfo=UTC)
TODAY = NOW.astimezone().date()


def cfg_with(rules: dict) -> Config:
    return Config.from_dict({"rules": rules})


def slow_ping(name="Pool Cam", p95=400.0):
    """A device answering every ping, with the given 95th-percentile latency."""
    return ProbeResult(name, "192.0.2.10", None, 20, 20, [20.0] * 17 + [p95] * 3)


def net003(cfg: Config, probes=None):
    ctx = Context(probes=probes or [slow_ping()], config=cfg, now=NOW)
    return run_rules(ctx, only=["NET-003"])[0]


# --- config.json -------------------------------------------------------------------


def test_rules_round_trip_and_keep_unknown_fields(tmp_path):
    paths = Paths(tmp_path)
    data = {
        "rules": {
            "NET-006": {"enabled": False},
            "NET-001@camera:pool": {"muted_until": "2026-12-31", "reason": "new access point"},
            "NET-003": {"thresholds": {"p95_ms": 400}, "from_a_newer_version": [1, 2]},
        }
    }
    config_mod.config_path(paths).parent.mkdir(parents=True)
    config_mod.config_path(paths).write_text(json.dumps(data), "utf-8")
    cfg = config_mod.load(paths)
    assert cfg.rules["NET-006"].enabled is False
    pool = cfg.rules["NET-001@camera:pool"]
    assert pool.muted is True and pool.muted_until == date(2026, 12, 31)
    assert cfg.rules["NET-003"].thresholds == {"p95_ms": 400.0}

    config_mod.save(cfg, paths)
    saved = json.loads(config_mod.config_path(paths).read_text("utf-8"))["rules"]
    assert saved == {
        "NET-001@camera:pool": {
            "muted": True,
            "muted_until": "2026-12-31",
            "reason": "new access point",
        },
        "NET-003": {"from_a_newer_version": [1, 2], "thresholds": {"p95_ms": 400}},
        "NET-006": {"enabled": False},
    }


@pytest.mark.parametrize(
    ("rules", "message"),
    [
        ([], "rules must be an object"),
        ({"net-001": {}}, "is not a check ID"),
        ({"NET-001": "off"}, "must be an object"),
        ({"NET-001": {"enabled": "no"}}, "enabled must be true or false"),
        ({"NET-001": {"muted_until": "next week"}}, "must be a date"),
        ({"NET-001": {"thresholds": {"losses_per_day": "ten"}}}, "must be a number"),
        ({"NET-001": {"thresholds": {"losses_per_day": -1}}}, "must be a number"),
        ({"NET-001@camera:pool": {"enabled": False}}, "can only be muted"),
        ({"NET-001@camera:pool": {"thresholds": {"losses_per_day": 2}}}, "can only be muted"),
    ],
)
def test_bad_rules_entries_stop_with_a_message(tmp_path, rules, message):
    paths = Paths(tmp_path)
    path = config_mod.config_path(paths)
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"rules": rules}), "utf-8")
    with pytest.raises(ConfigError, match=message):
        config_mod.load(paths)


def test_notes_for_entries_that_do_nothing():
    cfg = cfg_with(
        {
            "NET-006": {"enabled": False},
            "XYZ-999": {"enabled": False},
            "NET-003": {"thresholds": {"p99_ms": 100}},
        }
    )
    notes = rule_config_notes(cfg)
    assert "Turned off in config.json: NET-006." in notes
    assert any("no check XYZ-999" in n for n in notes)
    assert any("'p99_ms' for NET-003" in n and "p95_ms" in n for n in notes)


def test_every_threshold_has_a_number_default_and_is_documented():
    from pathlib import Path

    docs = Path(__file__).parents[1] / "docs" / "rules"
    for r in iter_rules():
        for name, default in r.thresholds.items():
            assert isinstance(default, int | float) and default >= 0, (r.rule_id, name)
            assert f"`{name}`" in (docs / f"{r.rule_id}.md").read_text("utf-8"), (
                f"docs/rules/{r.rule_id}.md does not mention threshold {name}"
            )


# --- turning checks off and thresholds ----------------------------------------------


def test_a_turned_off_check_does_not_run():
    ctx = Context(probes=[slow_ping()], config=cfg_with({"NET-003": {"enabled": False}}), now=NOW)
    assert [f for f in run_rules(ctx)[0] if f.rule_id == "NET-003"] == []
    assert [
        f for f in run_rules(Context(probes=[slow_ping()], now=NOW))[0] if f.rule_id == "NET-003"
    ]
    # Asking for it by name still runs it (used by tests and 'explain' tools).
    assert run_rules(ctx, only=["NET-003"])[0]


def test_thresholds_change_what_is_reported():
    assert net003(Config())  # 400 ms is over the default 300
    assert not net003(cfg_with({"NET-003": {"thresholds": {"p95_ms": 500}}}))
    (f,) = net003(cfg_with({"NET-003": {"thresholds": {"high_p95_ms": 350}}}))
    assert f.severity.label == "high"


def test_api002_follows_net003_link_limits():
    from bidoctor.api.snapshot import ApiSnapshot, CameraState
    from bidoctor.discovery import model

    cam = {"values": {"shortname": "cam1", "enabled": 1, "interval": 333334}, "keys": {}}
    bi = model.from_tree({"values": {}, "keys": {"Cameras": {"values": {}, "keys": {"cam1": cam}}}})
    live = CameraState("cam1", "Cam1", True, True, False, False, 15.0, 0, None)
    snap = ApiSnapshot(ok=True, commands={"camlist": "ok"}, cameras=[live])
    probe = slow_ping(name=bi.cameras[0].name)

    def sev(cfg):
        ctx = Context(bi=bi, api=snap, probes=[probe], config=cfg, now=NOW)
        return [f.severity.label for f in run_rules(ctx, only=["API-002"])[0]]

    assert sev(Config()) == ["medium"]  # 400 ms counts as a poor link
    assert sev(cfg_with({"NET-003": {"thresholds": {"p95_ms": 500}}})) == []  # link fine
    assert sev(cfg_with({"API-002": {"thresholds": {"fps_pct": 40}}})) == []  # 50% is fine


# --- muting -----------------------------------------------------------------------


def test_mute_by_check_and_by_finding_key():
    two = [slow_ping("Pool Cam"), slow_ping("Deck")]

    def muted(rules):
        return {f.subject: f.muted for f in net003(cfg_with(rules), two)}

    assert muted({}) == {"Pool Cam": False, "Deck": False}
    assert muted({"NET-003": {"muted": True}}) == {"Pool Cam": True, "Deck": True}
    assert muted({"NET-003@item:deck": {"muted": True}}) == {"Pool Cam": False, "Deck": True}
    # The whole check muted, one finding shown again.
    assert muted({"NET-003": {"muted": True}, "NET-003@item:deck": {"muted": False}}) == {
        "Pool Cam": True,
        "Deck": False,
    }


def test_mute_ends_on_its_date():
    def is_muted(until):
        (f,) = net003(cfg_with({"NET-003": {"muted_until": until}}))
        return f.muted

    assert is_muted(TODAY.isoformat())  # muted through the end of that day
    assert not is_muted("2020-01-01")
    # An ended mute on one finding falls back to the check's own mute.
    (f,) = net003(
        cfg_with(
            {"NET-003": {"muted": True}, "NET-003@item:pool cam": {"muted_until": "2020-01-01"}}
        )
    )
    assert f.muted


def test_muted_findings_are_not_counted_and_are_listed_apart():
    cfg = cfg_with({"NET-003@item:deck": {"muted": True, "reason": "being replaced"}})
    ctx = Context(probes=[slow_ping("Pool Cam"), slow_ping("Deck")], config=cfg, now=NOW)
    findings, errors = run_rules(ctx, only=["NET-003"])
    assert [f.muted for f in findings] == [False, True]  # muted ones sort last
    result = ScanResult(NOW, NOW, findings, errors, ctx, None)
    assert result.counts() == {"high": 0, "medium": 1, "low": 0, "info": 0, "muted": 1}
    data = result.to_dict()
    assert data["findings"][1]["muted"] is True and data["findings"][1]["muted_until"] is None

    html = render(data)
    assert html.count("bidoctor mute NET-003@item:pool cam") == 1
    assert "1 muted" in html and "being replaced" in html
    assert "bidoctor unmute NET-003@item:deck" in html


# --- commands ---------------------------------------------------------------------


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("BIDOCTOR_HOME", str(tmp_path))
    return Paths(tmp_path)


def saved_rules(paths):
    return json.loads(config_mod.config_path(paths).read_text("utf-8"))["rules"]


def test_rules_off_on_set_reset_commands(home, capsys):
    assert main(["rules", "off", "NET-006"]) == 0
    assert saved_rules(home) == {"NET-006": {"enabled": False}}
    assert main(["rules", "set", "NET-003", "p95_ms", "450"]) == 0
    assert saved_rules(home)["NET-003"] == {"thresholds": {"p95_ms": 450}}

    assert main(["rules", "--thresholds"]) == 0
    out = capsys.readouterr().out
    assert "NET-006" in out and "[off]" in out
    assert "p95_ms = 450 (default 300)" in out

    assert main(["rules", "on", "NET-006"]) == 0
    assert main(["rules", "reset", "NET-003"]) == 0
    assert saved_rules(home) == {}  # nothing left that changes anything


def test_rules_commands_reject_unknown_names(home, capsys):
    assert main(["rules", "off", "XYZ-999"]) == 1
    assert "no check XYZ-999" in capsys.readouterr().err
    assert main(["rules", "set", "NET-003", "p99_ms", "1"]) == 1
    assert "has no threshold 'p99_ms'" in capsys.readouterr().err
    assert main(["rules", "off", "NET-001@camera:pool"]) == 1
    assert "bidoctor mute" in capsys.readouterr().err
    assert not config_mod.config_path(home).exists()  # nothing was written


def test_mute_and_unmute_commands(home, capsys):
    assert main(["mute", "NET-001@camera:pool", "--days", "7", "--reason", "new AP"]) == 0
    entry = saved_rules(home)["NET-001@camera:pool"]
    assert entry["muted"] is True and entry["reason"] == "new AP"
    assert date.fromisoformat(entry["muted_until"]) > date.today()

    assert main(["unmute", "NET-001@camera:pool"]) == 0
    assert saved_rules(home) == {}

    # Unmuting one finding of a muted check keeps the check muted.
    assert main(["mute", "NET-001"]) == 0
    assert main(["unmute", "NET-001@camera:pool"]) == 0
    assert saved_rules(home) == {
        "NET-001": {"muted": True},
        "NET-001@camera:pool": {"muted": False},
    }
    assert main(["mute", "NET-001", "--until", "2001-01-01"]) == 1
    assert "in the past" in capsys.readouterr().err
    assert main(["mute", "nonsense"]) == 1


def test_damaged_config_is_not_overwritten_by_commands(home, capsys):
    path = config_mod.config_path(home)
    path.parent.mkdir(parents=True)
    path.write_text("{not json", "utf-8")
    assert main(["mute", "NET-001"]) == 1
    assert path.read_text("utf-8") == "{not json"


def test_rule_setting_defaults_are_pruned():
    cfg = Config()
    cfg.rule_setting("NET-001")  # created by an editing command, then left unchanged
    cfg.rules["NET-003"] = RuleSetting(thresholds={"p95_ms": 400})
    cfg.prune_rules()
    assert list(cfg.rules) == ["NET-003"]
    assert REGISTRY["NET-003"].thresholds["p95_ms"] == 300
