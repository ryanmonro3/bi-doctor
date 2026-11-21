from datetime import UTC, datetime, timedelta
from pathlib import Path

from bidoctor.cli.main import main
from bidoctor.discovery import events, sysinfo

FIX = Path(__file__).parent / "fixtures" / "bi6"
NS = "http://schemas.microsoft.com/win/2004/08/events/event"


def ev(provider, eid, when, channel="System", data=None):
    fields = "".join(f"<Data Name='{k}'>{v}</Data>" for k, v in (data or {}).items())
    return (
        f"<Event xmlns='{NS}'><System><Provider Name='{provider}'/><EventID>{eid}</EventID>"
        f"<TimeCreated SystemTime='{when}'/><EventRecordID>1</EventRecordID>"
        f"<Channel>{channel}</Channel></System><EventData>{fields}</EventData></Event>"
    )


def crash(when, offset="0000000000d36ab2", start="0x1dd79d885071a02"):
    return ev(
        "Application Error",
        1000,
        when,
        "Application",
        {
            "AppName": "BlueIris.exe",
            "AppVersion": "6.0.9.17",
            "ModuleName": "BlueIris.exe",
            "ExceptionCode": "c0000005",
            "FaultingOffset": offset,
            "ProcessCreationTime": start,
        },
    )


def test_fixture_history():
    h = events.load_history(FIX / "events.xml")
    assert h.crashes, "fixture should contain Blue Iris crashes"
    (top, n), *_ = h.by_signature().most_common(1)
    assert top == "BlueIris.exe+0xd36ab2 (c0000005)"
    assert n >= len(h.unplanned()) // 2
    assert all(c.app_version == "6.0.9.17" for c in h.crashes)
    assert any(c.uptime and c.uptime > timedelta(0) for c in h.crashes)
    assert h.service_restarts


def test_crash_during_windows_restart_is_planned():
    xml = (
        ev("User32", 1074, "2026-11-18T16:18:22.000Z", data={"param1": "Explorer.EXE"})
        + crash("2026-11-18T16:19:09.000Z")
        + ev("EventLog", 6006, "2026-11-18T16:20:41.000Z")
        + crash("2026-11-18T18:04:31.000Z")
    )
    h = events.interpret(events.parse_events(xml))
    assert [c.planned for c in h.crashes] == [True, False]
    assert len(h.unplanned()) == 1


def test_unexpected_shutdown_and_low_memory():
    xml = ev("Microsoft-Windows-Kernel-Power", 41, "2026-07-01T00:00:00Z") + ev(
        "Microsoft-Windows-Resource-Exhaustion-Detector", 2004, "2026-07-02T00:00:00Z"
    )
    h = events.interpret(events.parse_events(xml))
    assert [s.kind for s in h.shutdowns] == ["unexpected"]
    assert len(h.low_memory) == 1


def test_other_apps_ignored():
    other = ev(
        "Application Error",
        1000,
        "2026-07-01T00:00:00Z",
        "Application",
        {"AppName": "notepad.exe", "FaultingOffset": "1"},
    )
    assert events.interpret(events.parse_events(other)).crashes == []


def test_time_helpers():
    t = events.parse_system_time("2026-11-21T19:53:02.8896551Z")
    assert t == datetime(2026, 11, 21, 19, 53, 2, 889655, tzinfo=UTC)
    start = events.filetime("0x1dd79d885071a02")
    assert start and start.year == 2026
    assert events.filetime("") is None and events.filetime("0") is None


def test_signature_normalises_offset():
    h = events.interpret(events.parse_events(crash("2026-11-01T00:00:00Z", offset="0x1f4ee")))
    assert h.crashes[0].signature == "BlueIris.exe+0x1f4ee (c0000005)"


def test_sysinfo_normalize_and_fixture():
    raw = {"gpus": {"name": "x"}, "volumes": None, "defender": {"exclusion_paths": "C:\\BI"}}
    n = sysinfo.normalize(raw)
    assert n["gpus"] == [{"name": "x"}] and n["volumes"] == []
    assert n["defender"]["exclusion_paths"] == ["C:\\BI"]
    info = sysinfo.load(FIX / "sysinfo.json")
    assert any(r["profile"] == "Public" for r in info["firewall_rules"])
    assert {p["port"] for p in info["listening"]} >= {3389, 623, 16992}
    assert info["timezone"]["utc_offset_minutes"] == -300


def test_cli_discover_system(capsys):
    args = ["discover", "--system", "--events", str(FIX / "events.xml")]
    args += ["--sysinfo", str(FIX / "sysinfo.json")]
    assert main(args) == 0
    out = capsys.readouterr().out
    assert "crashes" in out and "BlueIris.exe+0xd36ab2" in out
    assert "Page file: automatic" in out
