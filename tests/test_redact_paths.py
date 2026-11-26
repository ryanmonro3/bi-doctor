"""Camera stream paths: credentials never reach the model, findings or the store."""

import pytest

from bidoctor.discovery import model
from bidoctor.discovery.redact import REDACTED, scrub_url
from bidoctor.monitor.collectors.settings import scrub_settings, settings_snapshot


@pytest.mark.parametrize(
    ("raw", "clean"),
    [
        ("/videostream.cgi?user=admin&pwd=hunter2", f"/videostream.cgi?user={REDACTED}&pwd={REDACTED}"),  # noqa: E501
        ("/cgi-bin/x?loginuse=a&loginpas=b&res=0", f"/cgi-bin/x?loginuse={REDACTED}&loginpas={REDACTED}&res=0"),  # noqa: E501
        ("rtsp://admin:hunter2@192.0.2.5:554/live", f"rtsp://{REDACTED}@192.0.2.5:554/live"),
        ("/h264Preview_01_main", "/h264Preview_01_main"),
        ("/stream?channel=1&subtype=0", "/stream?channel=1&subtype=0"),
        ("/s?Password=x&token=y", f"/s?Password={REDACTED}&token={REDACTED}"),
        ("", ""),
        (None, None),
    ],
)  # fmt: skip
def test_scrub_url(raw, clean):
    assert scrub_url(raw) == clean


def tree():
    cam = {"values": {"enabled": 1, "shortname": "gate", "ip": "192.0.2.5", "ip_port": 80,
                      "ip_path": "/videostream.cgi?user=admin&pwd=hunter2",
                      "ip_subpath": "/videostream.cgi?user=admin&pwd=hunter2"}, "keys": {}}  # fmt: skip  # noqa: E501
    return {"values": {}, "keys": {"Cameras": {"values": {}, "keys": {"Gate": cam}}}}


def test_model_snapshot_and_findings_never_hold_the_password():
    from bidoctor.rules.engine import Context, run_rules

    bi = model.from_tree(tree())
    assert "hunter2" not in repr(bi.cameras[0])
    snap = settings_snapshot(tree())
    assert "hunter2" not in repr(snap)
    findings, _ = run_rules(Context(bi=bi))
    assert any(f.rule_id == "CAM-001" for f in findings)  # same main and sub path
    assert "hunter2" not in repr([f.to_dict() for f in findings])


def test_older_snapshots_are_scrubbed_before_comparing():
    old = {"cameras": {"gate": {"values": {"ip_path": "/v?user=a&pwd=hunter2", "ip": "x"}}}}
    assert "hunter2" not in repr(scrub_settings(old))
    assert scrub_settings(old)["cameras"]["gate"]["values"]["ip"] == "x"
