"""The summary lines that replaced NET-006, and moving NET-005 mutes to NET-001."""

from bidoctor.analysis import triage
from bidoctor.core import config
from bidoctor.core.scan import rule_config_notes


def test_the_wifi_line_only_when_wifi_is_clearly_worse():
    assert "Wi-Fi links" in triage.link_line({"wifi": [20, 10], "wired": [0.5, 0]})
    assert triage.link_line({"wifi": [4], "wired": [0]}) is None  # under 5 a day
    assert triage.link_line({"wifi": [10], "wired": [3]}) is None  # not 5 times worse
    assert triage.link_line({"wifi": [20]}) is None  # nothing to compare with


def test_every_camera_at_the_same_moment():
    t = 1_800_000_000
    losses = {"a": [t, t + 5000], "b": [t + 20, t + 9000], "c": [t + 50], "d": [t + 30]}
    assert triage.same_moments(losses, 4) == 1  # t..t+50: all four; the rest alone
    assert triage.same_moments(losses, 5) == 1  # 4 of 5 is 80%
    assert triage.same_moments({"a": [t], "b": [t]}, 2) == 0  # too few cameras to tell
    assert triage.same_moments({k: [t + 100 * i] for i, k in enumerate("abcd")}, 4) == 0
    assert "once" in triage.same_moment_line(1) and triage.same_moment_line(0) is None


def test_a_mute_for_one_camera_moves_from_net005_to_net001():
    cfg = config.Config.from_dict({"rules": {
        "NET-005@camera:gate": {"muted": True, "reason": "known"},
        "NET-005@camera:pool": {"muted": True},
        "NET-001@camera:pool": {"muted": True, "muted_until": "2030-01-01"},
        "NET-005": {"enabled": False},
    }})  # fmt: skip
    assert (
        cfg.rules["NET-001@camera:gate"].muted
        and cfg.rules["NET-001@camera:gate"].reason == "known"
    )
    assert str(cfg.rules["NET-001@camera:pool"].muted_until) == "2030-01-01"  # its own wins
    assert "NET-005@camera:gate" not in cfg.rules
    assert "NET-005" in cfg.rules  # a whole-check entry is not moved: it would mute NET-001
    notes = rule_config_notes(cfg)
    assert any("NET-005 was replaced by NET-001" in n for n in notes)


def test_the_summary_is_at_the_top_of_the_report():
    from bidoctor.report.findings_html import render

    html = render({"summary": ["<b>Wired</b> cameras are stable"], "findings": []})
    assert "<ul class='summary'><li>&lt;b&gt;Wired&lt;/b&gt; cameras are stable</li></ul>" in html
