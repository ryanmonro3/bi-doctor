import json
from datetime import datetime
from pathlib import Path

import pytest

from bidoctor.core.discover import discover
from bidoctor.discovery import bilog, model, redact, registry

FIX = Path(__file__).parent / "fixtures" / "bi6"


@pytest.fixture(scope="module")
def tree():
    return registry.load_tree(FIX / "registry.json")


@pytest.fixture(scope="module")
def bi(tree):
    return model.from_tree(tree, connections={"cam-2": "wired", "cam3": "wired"})


def cam(bi, name):
    return next(c for c in bi.cameras if c.name == name)


def test_version_from_registry(bi):
    assert bi.version == "6.0.9.17"
    assert model.decode_registry_version(100665617) == "6.0.9.17"
    assert model.decode_registry_version(0) is None


def test_cameras(bi):
    assert [c.name for c in bi.cameras] == [f"cam-{i}" for i in range(1, 9)]
    assert all(c.enabled for c in bi.cameras)
    deck = cam(bi, "cam-2")
    assert str(deck.main_resolution) == "2688x1520"
    assert str(deck.sub_resolution) == "704x480"
    assert deck.connection == "wired"
    assert cam(bi, "cam-3").connection == "wired"  # matched by short name
    assert cam(bi, "cam-1").connection is None


def test_streams_and_watchdog(bi):
    yard = cam(bi, "cam-1")
    assert yard.main_path == "/stream1" and yard.sub_path == "/stream2"
    assert not yard.same_main_and_sub
    gate = cam(bi, "cam-5")
    # Top level 10, every profile 30; Blue Iris shows 30 (seen live).
    assert gate.watchdog and gate.watchdog.timeout == 10
    assert sorted(gate.watchdog_profiles) == [1, 2, 3, 4, 5, 6, 7]  # "OnLoss" is not a profile
    assert gate.watchdog_for(1).timeout == 30
    assert gate.watchdog_for(None).timeout == 10
    # A profile subkey without a timeout falls back to the top-level value.
    drive = cam(bi, "cam-3")
    assert drive.watchdog_for(1).timeout == 10 and drive.watchdog_for(1).enabled
    # Only profile values, no top level.
    front = cam(bi, "cam-4")
    assert front.watchdog is None and front.watchdog_for(1).timeout == 30
    assert front.watchdog_for(None) is None
    assert gate.expected_fps == 17.0
    assert cam(bi, "cam-1").expected_fps == 30.0


def test_storage_web_location(bi):
    new = next(f for f in bi.storage if f.name == "New")
    assert new.size_limit_gb == 900.0 and new.limit_by_size
    assert new.path.endswith("New")
    alerts = next(f for f in bi.storage if f.name == "Alerts")
    assert alerts.age_limit_hours == 168
    assert bi.web.enabled and bi.web.port == 81 and not bi.web.https_enabled
    assert bi.web.external_address
    assert bi.location.latitude == pytest.approx(39.81, abs=0.01)
    assert bi.runs_as_service is True
    assert bi.log_path_pattern.lower().endswith(r"\log\%y%m.txt")


def test_no_secrets_in_output(bi):
    text = json.dumps(bi.to_dict())

    def walk(d):
        if isinstance(d, dict):
            for k, v in d.items():
                assert not redact.is_secret_name(k) or k in {"https", "https_enabled"}, k
                walk(v)
        elif isinstance(d, list):
            for x in d:
                walk(x)

    walk(bi.to_dict())
    assert "ippw" not in text


@pytest.mark.parametrize(
    "name", ["ippw", "password", "alpr_token", "certpass", "flashkey", "ngrokauthe", "pw"]
)
def test_secret_names(name):
    assert redact.is_secret_name(name)


@pytest.mark.parametrize("name", ["authenticate", "keyrate", "accel_key", "port", "ip"])
def test_not_secret_names(name):
    assert not redact.is_secret_name(name)


def test_fingerprint():
    a = redact.fingerprint("hunter2", b"salt-a")
    assert a == redact.fingerprint("hunter2", b"salt-a")
    assert a != redact.fingerprint("hunter2", b"salt-b")
    assert "hunter2" not in a
    assert redact.redact_values({"ippw": "x", "port": 80}) == {"ippw": "<redacted>", "port": 80}


def test_normalize_drops_secrets_and_skipped_keys():
    t = registry.normalize_tree(
        {
            "values": {"password": "x", "port": 1},
            "keys": {"Registration": {"values": {"a": 1}}, "Cameras": {}},
        }
    )
    assert t["values"] == {"port": 1}
    assert list(t["keys"]) == ["Cameras"]
    assert registry.subtree(t, "cameras") == {"values": {}, "keys": {}}


# --- log reading ---------------------------------------------------------------

LOG = FIX / "log" / "202611.txt"


def test_fixture_log_parses():
    stats = bilog.LogStats()
    entries = list(bilog.read_log(LOG, stats))
    assert stats.formats["202611.txt"] == "%m/%d/%Y %I:%M:%S.%f %p"
    assert stats.errors == 0
    assert len(entries) > 1000
    assert all(e.time.year == 2026 and e.time.month == 11 for e in entries)
    restarts = [e for e in entries if e.message.startswith("Restarted after unexpected")]
    assert restarts
    assert any(e.message.startswith("Signal:") for e in entries)


def _rewrite(fmt_out: str, tmp_path: Path, name: str = "202611.txt") -> Path:
    out = []
    for line in LOG.read_text(encoding="utf-8").splitlines()[:400]:
        parts = bilog.split_line(line)
        if not parts or parts[1] == "time":
            continue
        t = datetime.strptime(parts[1], "%m/%d/%Y %I:%M:%S.%f %p")
        stamp = t.strftime(fmt_out)[:-3]  # milliseconds
        out.append("\t".join([parts[0], stamp, parts[2], parts[3]]))
    p = tmp_path / name
    p.write_text("\n".join(out), encoding="utf-8")
    return p


@pytest.mark.parametrize(
    ("fmt_out", "expected"),
    [
        ("%d/%m/%Y %H:%M:%S.%f", "%d/%m/%Y %H:%M:%S.%f"),
        ("%d.%m.%Y %H:%M:%S.%f", "%d.%m.%Y %H:%M:%S.%f"),
        ("%Y-%m-%d %H:%M:%S.%f", "%Y-%m-%d %H:%M:%S.%f"),
    ],
)
def test_regional_formats(tmp_path, fmt_out, expected):
    stats = bilog.LogStats()
    entries = list(bilog.read_log(_rewrite(fmt_out, tmp_path), stats))
    assert stats.formats["202611.txt"] == expected
    assert stats.errors == 0 and entries


def test_ambiguous_dates_use_file_month(tmp_path):
    # 5 November written day-first: 05/11/2026 is also a valid US date (May 11).
    p = tmp_path / "202611.txt"
    p.write_text("0\t05/11/2026 13:01:02.000\tApp\tStarted\n", encoding="utf-8")
    stats = bilog.LogStats()
    (entry,) = bilog.read_log(p, stats)
    assert (entry.time.month, entry.time.day) == (11, 5)


def test_unparseable_lines_are_counted(tmp_path):
    p = tmp_path / "202611.txt"
    p.write_text(
        "level\ttime\tobject\tmessage\n"
        "0\t11/20/2026 1:00:00.000 AM\tApp\tok\n"
        "garbage without tabs\n"
        "0\tnot a date\tApp\tbad\n",
        encoding="utf-8",
    )
    stats = bilog.LogStats()
    assert len(list(bilog.read_log(p, stats))) == 1
    assert stats.errors == 2 and stats.lines == 3


def test_log_files_pattern(tmp_path):
    for n in ("202610.txt", "202611.txt", "notes.md"):
        (tmp_path / n).write_text("", encoding="utf-8")
    files = bilog.log_files(str(tmp_path / "%Y%m.txt"))
    assert [f.name for f in files] == ["202610.txt", "202611.txt"]


def test_discover_with_fixture(tree):
    d = discover(tree, log_dir=FIX / "log")
    assert d.log_stats and d.log_stats.parsed > 1000
    data = d.to_dict()
    assert data["blue_iris"]["version"] == "6.0.9.17"
    assert data["log"]["unparsed"] == 0


def test_cli_discover_text_and_json(capsys):
    from bidoctor.cli.main import main

    args = ["discover", "--registry", str(FIX / "registry.json"), "--log-dir", str(FIX / "log")]
    assert main(args) == 0
    text = capsys.readouterr().out
    assert "Blue Iris 6.0.9.17 (service)" in text
    assert "cam-8" in text and "New" in text
    assert main([*args, "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert len(data["blue_iris"]["cameras"]) == 8
