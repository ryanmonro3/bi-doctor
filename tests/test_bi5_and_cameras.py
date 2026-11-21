"""Blue Iris 5 registry differences and unusual camera setups.

There is no real Blue Iris 5 capture in the fixtures yet. The 5.x tree here is
SYNTHETIC and covers only the differences known from the 6.x code paths:
a 5.x packed version number, an install path in ``AppPath`` instead of
``AppPath4``, and cameras without the newer ``mainxres``/``mainyres`` values.
Replace it with a sanitised real 5.x capture when one is available.
"""

from bidoctor.core.scan import _targets
from bidoctor.discovery import model
from bidoctor.rules.engine import Context, run_rules


def cam(**values):
    return {"values": {"enabled": 1, **values}, "keys": {}}


def tree(cameras, install=None, version=None, options=None):
    return {
        "values": {"version": version} if version else {},
        "keys": {
            "Cameras": {"values": {}, "keys": cameras},
            "Install": {"values": install or {}, "keys": {}},
            "Options": {"values": options or {}, "keys": {}},
        },
    }


BI5 = tree(
    {
        "Old cam": cam(shortname="old", ip="192.0.2.20", ip_port=80, ip_port2=554,
                       xres=1920, yres=1080, interval=666667),
    },
    install={"AppPath": r"C:\Program Files\Blue Iris 5"},
    version=(5 << 24) | (5 << 16) | (0 << 8) | 12,
)  # fmt: skip


def test_bi5_version_and_install_path():
    bi = model.from_tree(BI5)
    assert bi.version == "5.5.0.12"
    assert bi.install_path == r"C:\Program Files\Blue Iris 5"
    assert bi.exe_path == r"C:\Program Files\Blue Iris 5\BlueIris.exe"


def test_bi5_camera_without_main_resolution_falls_back():
    (c,) = model.from_tree(BI5).cameras
    assert str(c.main_resolution) == "1920x1080"  # from xres/yres
    assert c.expected_fps == 15.0


def test_bi5_tree_runs_every_rule_without_errors():
    findings, errors = run_rules(Context(bi=model.from_tree(BI5)))
    assert errors == []


def test_network_targets_for_unusual_cameras():
    bi = model.from_tree(
        tree(
            {
                "HTTP only": cam(shortname="h", ip="192.0.2.31", ip_port=8080),
                "Both ports": cam(shortname="b", ip="192.0.2.32", ip_port=80, ip_port2=554),
                "Off": {"values": {"enabled": 0, "ip": "192.0.2.33", "ip_port": 80}, "keys": {}},
                "Local": cam(shortname="l", ip="127.0.0.1", ip_port=80),
                "No address": cam(shortname="n", ip_port=80),
            }
        )
    )
    targets = {t.name: t for t in _targets(bi, {"gateway": "192.0.2.1"}, "1.1.1.1")}
    assert targets["HTTP only"].port == 8080 and targets["HTTP only"].fallback_port is None
    assert targets["Both ports"].port == 554 and targets["Both ports"].fallback_port == 80
    assert "Off" not in targets  # disabled cameras are not pinged
    assert "Local" not in targets  # software cameras on this PC
    assert "No address" not in targets
    assert targets["Router"].address == "192.0.2.1"
    assert targets["Internet"].address == "1.1.1.1"


def test_no_gateway_means_no_router_target():
    bi = model.from_tree(tree({}))
    unset = "0.0.0.0"  # noqa: S104 - what Windows reports with no gateway; never bound
    for info in ({}, {"gateway": None}, {"gateway": ""}, {"gateway": unset}):
        names = [t.name for t in _targets(bi, info, "1.1.1.1")]
        assert names == ["Internet"]


def test_disabled_camera_is_ignored_by_camera_rules():
    bi = model.from_tree(
        tree({"Off": {"values": {"enabled": 0, "ip_path": "/x", "ip_subpath": "/x"}, "keys": {}}})
    )
    findings, errors = run_rules(Context(bi=bi), only=["CAM-001", "CAM-002", "CAM-004"])
    assert errors == [] and findings == []
