from pathlib import Path

from bidoctor.core import config
from bidoctor.core.open_report import latest_report, view_copy
from bidoctor.core.paths import Paths
from bidoctor.core.setup_wizard import parse_location, run_setup
from bidoctor.discovery.registry import load_tree

FIX = Path(__file__).parent / "fixtures" / "bi6"


def test_parse_location():
    loc = parse_location("40.71, -74.006")
    assert (loc.latitude, loc.longitude) == (40.71, -74.006)
    assert parse_location("40.7;-74") is not None
    assert parse_location("abc") is None and parse_location("95, 10") is None


def test_setup_wizard_saves_answers(tmp_path):
    paths = Paths(tmp_path)
    answers = iter(
        ["w", "x", "f", "", "w", "", "", "", "", "nonsense", "40.71, -74.01", "13", "12"]
    )
    out = []
    cfg = run_setup(
        ask=lambda prompt: next(answers),
        say=out.append,
        paths=paths,
        tree=load_tree(FIX / "registry.json"),
    )
    # Stored by Blue Iris short name (cam1), not display name (cam-1).
    assert cfg.connections["cam1"] == "wired"
    assert cfg.connections["cam-2"] == "wifi"  # "x" was rejected and asked again
    assert cfg.connections["cam4"] == "wired"
    assert "cam-1" not in cfg.connections
    assert cfg.location.latitude == 40.71 and cfg.location.source == "user"
    saved = config.load(paths)
    assert saved.connections == cfg.connections and saved.setup_done
    assert cfg.clock == "12h" and saved.clock == "12h"  # "13" was rejected
    assert any("Please answer" in line for line in out)


def test_setup_keeps_blue_iris_location_when_blank(tmp_path):
    paths = Paths(tmp_path)
    cfg = run_setup(
        ask=lambda p: "", say=lambda s: None, paths=paths, tree=load_tree(FIX / "registry.json")
    )
    assert cfg.location and cfg.location.source == "blue-iris"
    assert cfg.connections == {}


def test_config_roundtrip_and_bad_file(tmp_path):
    import json

    import pytest

    paths = Paths(tmp_path)
    assert config.load(paths) == config.Config()
    config.config_path(paths).parent.mkdir(parents=True)
    config.config_path(paths).write_text("{not json", "utf-8")
    with pytest.raises(config.ConfigError):  # never silently replaced by defaults
        config.load(paths)
    cfg = config.Config(connections={"a": "wired", "b": "bogus"})
    config.save(cfg, paths)
    assert config.load(paths).connections == {"a": "wired"}
    data = json.loads(config.config_path(paths).read_text("utf-8"))
    assert data["config_version"] == config.CONFIG_VERSION


def test_config_versions(tmp_path):
    import json

    import pytest

    paths = Paths(tmp_path)
    p = config.config_path(paths)
    p.parent.mkdir(parents=True)
    p.write_text(json.dumps({"connections": {"Front Gate": "wifi"}}), "utf-8")
    old = config.load(paths)
    assert old.config_version == 0 and old.connections == {"Front Gate": "wifi"}
    config.save(old, paths)  # upgrading the file is allowed
    assert config.load(paths).config_version == config.CONFIG_VERSION

    p.write_text(json.dumps({"config_version": 99, "setup_done": True}), "utf-8")
    newer = config.load(paths)
    with pytest.raises(config.ConfigError):  # do not drop settings we do not understand
        config.save(newer, paths)


def test_monitor_settings_defaults_and_limits():
    cfg = config.Config()
    assert cfg.monitor_ping_seconds == 1 and cfg.retention_days == 30
    assert config.Config.from_dict({}).retention_days == 30
    odd = config.Config.from_dict(
        {"monitor_ping_seconds": 0, "retention_days": 5000, "config_version": 1}
    )
    assert odd.monitor_ping_seconds == 1 and odd.retention_days == 365  # clamped
    junk = config.Config.from_dict({"monitor_ping_seconds": "fast", "retention_days": True})
    assert junk.monitor_ping_seconds == 1 and junk.retention_days == 30
    assert config.Config.from_dict({"monitor_ping_seconds": 5}).monitor_ping_seconds == 5


def test_setup_moves_old_display_name_tags(tmp_path):
    import json

    paths = Paths(tmp_path)
    p = config.config_path(paths)
    p.parent.mkdir(parents=True)
    p.write_text(json.dumps({"connections": {"cam-1": "wifi"}}), "utf-8")
    cfg = run_setup(
        ask=lambda p: "", say=lambda s: None, paths=paths, tree=load_tree(FIX / "registry.json")
    )
    assert cfg.connections == {"cam1": "wifi"}


def test_latest_report_and_view_copy(tmp_path, monkeypatch):
    paths = Paths(tmp_path)
    old = paths.reports / "scan-1"
    new = paths.reports / "scan-2"
    for i, d in enumerate((old, new)):
        d.mkdir(parents=True)
        f = d / "findings.html"
        f.write_text(f"<p>{i}</p>", "utf-8")
        import os

        os.utime(f, (1000 + i, 1000 + i))
    assert latest_report(paths) == new / "findings.html"
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "user"))
    copy = view_copy(new / "findings.html")
    assert copy.read_text("utf-8") == "<p>1</p>"
    assert latest_report(Paths(tmp_path / "none")) is None


def test_zip_codes_are_looked_up_on_this_pc():
    from bidoctor.core import zipcodes

    assert zipcodes.normalise(" 10001 ") == "10001"
    assert zipcodes.normalise("10001-1234") == "10001"
    assert zipcodes.normalise("1000") is None and zipcodes.normalise("40.71, -74") is None
    lat, lon = zipcodes.lookup("10001")  # Manhattan
    assert abs(lat - 40.75) < 0.1 and abs(lon + 74.0) < 0.1
    assert zipcodes.lookup("00000") is None


def test_setup_takes_a_zip_code(tmp_path):
    paths = Paths(tmp_path)
    zips = iter(["00000", "90210"])
    out = []
    cfg = run_setup(
        ask=lambda prompt: next(zips) if "ZIP code" in prompt else "",
        say=out.append,
        paths=paths,
        tree=load_tree(FIX / "registry.json"),
    )
    assert cfg.location.source == "zip" and cfg.location.zip == "90210"
    assert abs(cfg.location.latitude - 34.1) < 0.1  # Beverly Hills
    assert any("00000 is not in" in line for line in out)
    saved = config.load(paths)
    assert saved.location == cfg.location
    # Next time the ZIP code is offered as the answer to keep.
    prompts = []
    run_setup(
        ask=lambda p: prompts.append(p) or "",
        say=lambda s: None,
        paths=paths,
        tree=load_tree(FIX / "registry.json"),
    )
    assert any("[ZIP 90210]" in p for p in prompts)


def test_damaged_location_is_ignored_and_files_without_zip_are_unchanged(tmp_path):
    assert config.Config.from_dict({"location": {"latitude": "x"}}).location is None
    assert config.Config.from_dict({"location": {"latitude": 95, "longitude": 0}}).location is None
    cfg = config.Config(location=config.Location(40.71, -74.01, "user"))
    assert cfg.to_dict()["location"] == {"latitude": 40.71, "longitude": -74.01, "source": "user"}


def test_the_zip_code_is_saved_where_bi_doctor_0_2_can_read_the_file(tmp_path):
    import json

    paths = Paths(tmp_path)
    cfg = config.Config(location=config.Location(34.1, -118.41, "zip", "90210"))
    config.save(cfg, paths)
    data = json.loads(config.config_path(paths).read_text("utf-8"))
    assert data["location"] == {"latitude": 34.1, "longitude": -118.41, "source": "zip"}
    assert data["location_zip"] == "90210"
    # bi-doctor 0.2 did Location(**loc): only these three keys are allowed in it.
    assert set(data["location"]) == {"latitude", "longitude", "source"}
    assert config.load(paths) == cfg
    # Files from the 0.3 pre-release had the ZIP code inside the location.
    old = {"location": {"latitude": 34.1, "longitude": -118.41, "source": "zip", "zip": "90210"}}
    assert config.Config.from_dict(old).location == cfg.location


def test_zip_codes_ascii_digits_and_the_zip_prefix():
    from bidoctor.core import zipcodes

    assert zipcodes.normalise("ZIP 90210") == "90210"  # as setup offers it
    assert zipcodes.normalise("zip90210") == "90210"
    assert zipcodes.normalise("\u0661\u0662\u0663\u0664\u0665") is None  # Arabic-Indic digits
