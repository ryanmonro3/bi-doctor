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
    answers = iter(["w", "x", "f", "", "w", "", "", "", "", "nonsense", "40.71, -74.01"])
    out = []
    cfg = run_setup(
        ask=lambda prompt: next(answers),
        say=out.append,
        paths=paths,
        tree=load_tree(FIX / "registry.json"),
    )
    assert cfg.connections["cam-1"] == "wired"
    assert cfg.connections["cam-2"] == "wifi"  # "x" was rejected and asked again
    assert cfg.connections["cam-4"] == "wired"
    assert cfg.location.latitude == 40.71 and cfg.location.source == "user"
    saved = config.load(paths)
    assert saved.connections == cfg.connections and saved.setup_done
    assert any("Please answer" in line for line in out)


def test_setup_keeps_blue_iris_location_when_blank(tmp_path):
    paths = Paths(tmp_path)
    cfg = run_setup(
        ask=lambda p: "", say=lambda s: None, paths=paths, tree=load_tree(FIX / "registry.json")
    )
    assert cfg.location and cfg.location.source == "blue-iris"
    assert cfg.connections == {}


def test_config_roundtrip_and_bad_file(tmp_path):
    paths = Paths(tmp_path)
    assert config.load(paths) == config.Config()
    config.config_path(paths).parent.mkdir(parents=True)
    config.config_path(paths).write_text("{not json", "utf-8")
    assert config.load(paths) == config.Config()
    cfg = config.Config(connections={"a": "wired", "b": "bogus"})
    config.save(cfg, paths)
    assert config.load(paths).connections == {"a": "wired"}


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
