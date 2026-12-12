"""Rules: a known-answer test on the sanitised real system plus pass/fail cases per rule."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import pytest

from bidoctor.analysis.logsummary import CameraSignal, LogSummary, summarize
from bidoctor.core.config import Config
from bidoctor.core.probe import ProbeResult
from bidoctor.core.scan import ScanInputs, run_scan
from bidoctor.discovery import events, model
from bidoctor.discovery.bilog import LogEntry
from bidoctor.rules.engine import REGISTRY, Context, iter_rules, run_rules

FIX = Path(__file__).parent / "fixtures" / "bi6"
EST = timezone(timedelta(hours=-5))


# --- known answer ------------------------------------------------------------------


@pytest.fixture(scope="module")
def scan(tmp_path_factory):
    from bidoctor.discovery.registry import load_tree

    out = tmp_path_factory.mktemp("scan")
    return run_scan(
        ScanInputs(
            tree=load_tree(FIX / "registry.json"),
            log_files=[FIX / "log" / "202611.txt"],
            events_xml=FIX / "events.xml",
            sysinfo_json=FIX / "sysinfo.json",
            ping_seconds=0,
            tz=EST,
        ),
        out_dir=out,
    )


def ids(findings, subject=None):
    return {(f.rule_id, f.subject) if subject else f.rule_id for f in findings}


def test_known_answers(scan):
    found = ids(scan.findings)
    for rule_id in ("STB-001", "STB-002", "SEC-001", "SEC-002", "SEC-003", "SEC-004", "SYS-001"):
        assert rule_id in found, rule_id
    subj = ids(scan.findings, subject=True)
    # Front Gate drops often and has watchdog timeout 10 at the top level, but 30 in
    # every profile, and Blue Iris uses the profile value. Not reported (seen live).
    assert ("CAM-003", "cam-5") not in subj
    assert ("NET-007", "cam-5") in subj  # losses at certain times of day
    assert ("NET-007", "cam-6") in subj
    assert ("SEC-003", "Remote Desktop") in subj and ("SEC-003", "Intel AMT") in subj
    assert not scan.errors


def test_known_answer_details(scan):
    by = {f.rule_id: f for f in scan.findings}
    assert "0xd36ab2" in " ".join(by["STB-002"].evidence)
    assert "6.1" in by["SEC-004"].summary and "security" in by["SEC-004"].summary
    assert "default point" in by["SYS-001"].summary


def test_report_files(scan):
    import json

    data = json.loads((scan.report_dir / "findings.json").read_text("utf-8"))
    assert data["counts"]["high"] >= 4
    assert data["schema"] == "bi-doctor/findings" and data["schema_version"] == 1
    assert all("key" in f for f in data["findings"])
    html = (scan.report_dir / "findings.html").read_text("utf-8")
    assert "Blue Iris keeps crashing at the same place" in html
    assert "http://" not in html.replace("https://github.com", "")  # no external resources


def test_finding_keys_are_stable(scan):
    keys = {f.key for f in scan.findings}
    # Front Gate is "cam-5" in the fixture, short name "cam5": the key uses the short name.
    assert "NET-007@camera:cam5" in keys
    assert "SEC-003@item:remote desktop" in keys
    assert "STB-001" in keys  # findings without a subject use the rule ID alone
    # Renaming a camera's display name keeps the key.
    bi = bi_with(camera("Old name", shortname="gate", ip_path="/x", ip_subpath="/x"))
    renamed = bi_with(camera("New name", shortname="gate", ip_path="/x", ip_subpath="/x"))
    k1 = {f.key for f in run(Context(bi=bi), "CAM-001")}
    k2 = {f.key for f in run(Context(bi=renamed), "CAM-001")}
    assert k1 == k2 == {"CAM-001@camera:gate"}


def test_every_rule_has_docs():
    docs = Path(__file__).parents[1] / "docs" / "rules"
    missing = [r.rule_id for r in iter_rules() if not (docs / f"{r.rule_id}.md").is_file()]
    assert not missing, missing


def test_rule_docs_are_written_and_titled():
    docs = Path(__file__).parents[1] / "docs" / "rules"
    for r in iter_rules():
        text = (docs / f"{r.rule_id}.md").read_text("utf-8")
        assert "To be written" not in text, r.rule_id
        assert text.startswith(f"# {r.rule_id}: "), r.rule_id
        for heading in ("## What it checks", "## Why it matters", "## How to fix it"):
            assert heading in text, (r.rule_id, heading)


# --- synthetic helpers ---------------------------------------------------------------


def camera(name, **values):
    base = {"shortname": name, "enabled": 1, "ip": "192.0.2.10", "ip_port": 80}
    base.update(values)
    keys = {}
    if "watchdog" in base:
        keys["Watchdog"] = {"values": base.pop("watchdog"), "keys": {}}
    return name, {"values": base, "keys": keys}


def bi_with(*cams, options=None, server=None, folders=None):
    tree = {
        "values": {"version": 100665617},
        "keys": {
            "Cameras": {"values": {}, "keys": dict(cams)},
            "Options": {"values": options or {}, "keys": {}},
            "server": {"values": server or {}, "keys": {}},
            "clips": {"values": {}, "keys": {"folders": {"values": {}, "keys": folders or {}}}},
        },
    }
    return model.from_tree(tree)


T0 = datetime(2026, 11, 1, 0, 0)


def logs_with(cam, losses_per_day=0, days=20, hours=(12,), **extra):
    entries = [
        LogEntry(0, T0, "App", "start"),
        LogEntry(0, T0 + timedelta(days=days), "App", "end"),
    ]
    for d in range(days):
        for i in range(losses_per_day):
            h = hours[i % len(hours)]
            entries.append(
                LogEntry(
                    0,
                    T0 + timedelta(days=d, hours=h, minutes=i % 60),
                    cam,
                    "Signal: main stream loss",
                )
            )
    for msg, when in extra.get("messages", []):
        entries.append(LogEntry(0, when, "App", msg))
    return summarize(entries)


def run(ctx, rule_id):
    return [f for f in run_rules(ctx, only=[rule_id])[0]]


def crash_xml(n, start=datetime(2026, 11, 10, tzinfo=UTC), offset="0000000000d36ab2"):
    ns = "http://schemas.microsoft.com/win/2004/08/events/event"
    out = []
    for i in range(n):
        t = (start + timedelta(hours=7 * i)).strftime("%Y-%m-%dT%H:%M:%S.0Z")
        out.append(
            f"<Event xmlns='{ns}'><System><Provider Name='Application Error'/>"
            f"<EventID>1000</EventID><TimeCreated SystemTime='{t}'/><EventRecordID>{i}"
            "</EventRecordID><Channel>Application</Channel></System><EventData>"
            "<Data Name='AppName'>BlueIris.exe</Data><Data Name='AppVersion'>6.0.9.17</Data>"
            "<Data Name='ModuleName'>BlueIris.exe</Data><Data Name='ExceptionCode'>c0000005"
            f"</Data><Data Name='FaultingOffset'>{offset}</Data></EventData></Event>"
        )
    return events.interpret(events.parse_events("".join(out)))


# --- camera rules ----------------------------------------------------------------------


def test_cam001_same_main_and_sub():
    bad = bi_with(camera("a", ip_path="/s2", ip_subpath="/s2"))
    good = bi_with(camera("a", ip_path="/s1", ip_subpath="/s2"))
    assert run(Context(bi=bad), "CAM-001") and not run(Context(bi=good), "CAM-001")


def test_cam002_no_sub_stream():
    bad = bi_with(camera("a", mainxres=2560, mainyres=1440))
    good = bi_with(camera("a", mainxres=2560, mainyres=1440, ip_subpath="/s2"))
    small = bi_with(camera("a", mainxres=640, mainyres=360))
    hd = bi_with(camera("a", mainxres=1920, mainyres=1080))  # "2 MP": guide says over 2 MP
    assert run(Context(bi=bad), "CAM-002")
    assert not run(Context(bi=good), "CAM-002") and not run(Context(bi=small), "CAM-002")
    assert not run(Context(bi=hd), "CAM-002")


def test_cam003_short_watchdog():
    wd = {"enabled": 1, "timeout": 10}
    bi = bi_with(camera("a", watchdog=wd))
    assert run(Context(bi=bi, logs=logs_with("a", 5)), "CAM-003")
    assert not run(Context(bi=bi, logs=logs_with("a", 1)), "CAM-003")
    long = bi_with(camera("a", watchdog={"enabled": 1, "timeout": 30}))
    assert not run(Context(bi=long, logs=logs_with("a", 5)), "CAM-003")


def test_cam003_uses_the_active_profile():
    from bidoctor.api.snapshot import ApiSnapshot

    # Seen live: top-level timeout 10, every profile 30, Blue Iris shows 30.
    name, cam = camera("a", watchdog={"enabled": 1, "timeout": 10})
    cam["keys"]["Watchdog"]["keys"] = {
        "1": {"values": {"enabled": 1, "timeout": 30}, "keys": {}},
        "2": {"values": {"enabled": 1, "timeout": 5}, "keys": {}},
        "OnLoss": {"values": {"timeout": 1}, "keys": {}},
    }
    bi = bi_with((name, cam))
    logs = logs_with("a", 5)
    assert not run(Context(bi=bi, logs=logs), "CAM-003")  # no API: profile 1 assumed

    def in_profile(p):
        return Context(bi=bi, logs=logs, api=ApiSnapshot(ok=True, status={"profile": p}))

    assert not run(in_profile(1), "CAM-003")
    (f,) = run(in_profile(2), "CAM-003")
    assert "5 seconds" in f.summary
    assert "Setting from the active profile, 2" in f.evidence
    # A profile without its own values uses the top level.
    (f,) = run(in_profile(3), "CAM-003")
    assert "10 seconds" in f.summary


def test_cam004_duplicates():
    dup = bi_with(camera("a", ip_path="/x"), camera("b", ip_path="/x"))
    ok = bi_with(camera("a", ip_path="/x"), camera("b", ip_path="/y"))
    assert run(Context(bi=dup), "CAM-004") and not run(Context(bi=ok), "CAM-004")


# --- network rules ----------------------------------------------------------------------


def test_net001_frequent_loss():
    bi = bi_with(camera("a"))
    assert run(Context(bi=bi, logs=logs_with("a", 10)), "NET-001")
    assert not run(Context(bi=bi, logs=logs_with("a", 2)), "NET-001")
    high = run(Context(bi=bi, logs=logs_with("a", 60)), "NET-001")
    assert high[0].severity.label == "high"


def test_net007_uses_the_blue_iris_location():
    bi = bi_with(camera("a"), options={"latitude": 40.7, "longitude": -74.0})
    day = logs_with("a", 6, hours=(11, 12, 13))
    (f,) = run(Context(bi=bi, logs=day, tz=EST), "NET-007")
    assert "between 11:00 and 14:00" in f.summary
    assert any("(Blue Iris settings)" in e for e in f.evidence)


def probe_result(name, received, sent=60, rtt=10.0, port_ok=3):
    return ProbeResult(name, "192.0.2.10", 554, sent, received, [rtt] * received, port_ok, 3)


def test_net003_and_net004_probes():
    assert run(Context(probes=[probe_result("a", 50)]), "NET-003")
    assert run(Context(probes=[probe_result("a", 60, rtt=800)]), "NET-003")
    assert not run(Context(probes=[probe_result("a", 60)]), "NET-003")
    dead = probe_result("a", 0, port_ok=0)
    assert run(Context(probes=[dead]), "NET-004")
    assert not run(Context(probes=[dead]), "NET-003")
    assert not run(Context(probes=[probe_result("a", 0, port_ok=3)]), "NET-004")


def test_net004_router_that_ignores_pings_is_info():
    router = ProbeResult("Router", "192.0.2.1", None, 60, 0)
    internet = ProbeResult("Internet", "198.51.100.1", None, 60, 60, [5.0] * 60)
    (f,) = run(Context(probes=[router, internet]), "NET-004")
    assert f.severity.label == "info"
    assert [x.severity.label for x in run(Context(probes=[router]), "NET-004")] == ["high"]


def test_net001_has_a_lower_limit_for_wired_cameras_and_a_summary_line():
    from bidoctor.rules.network import summary

    bi = bi_with(camera("w"), camera("f"))
    cfg = Config(connections={"w": "wired", "f": "wifi"})
    entries = logs_with("w", 2)  # 2 a day: below 5, but wired
    entries.signal["f"] = CameraSignal("f", losses=[T0 + timedelta(hours=i) for i in range(400)])
    ctx = Context(bi=bi, logs=entries, config=cfg)
    by_subject = {f.subject: f for f in run(ctx, "NET-001")}
    assert set(by_subject) == {"w", "f"}
    assert "is wired but lost its stream" in by_subject["w"].summary
    assert by_subject["w"].key == "NET-001@camera:w"  # where a NET-005 mute moves to
    assert any("losses are on the Wi-Fi links" in s for s in summary(ctx))
    untagged = Context(bi=bi, logs=logs_with("w", 2), config=Config())
    assert not run(untagged, "NET-001")  # untagged: the Wi-Fi limit applies
    assert not run(Context(bi=bi, logs=logs_with("w", 0), config=cfg), "NET-001")


# --- stability rules --------------------------------------------------------------------


def test_stb001_and_stb002():
    h = crash_xml(20)
    ctx = Context(history=h)
    assert run(ctx, "STB-001") and run(ctx, "STB-002")
    assert not run(Context(history=crash_xml(3)), "STB-002")
    spread = [crash_xml(4, offset=o).crashes for o in ("d36ab2", "1f4ee", "d0bf50")]
    mixed = events.History(sum(spread, []), [], [], [], None, None)
    assert not run(Context(history=mixed), "STB-002")
    assert not run(Context(history=crash_xml(0)), "STB-001")


def test_stb001_falls_back_to_blue_iris_log():
    logs = logs_with(
        "a",
        0,
        messages=[
            ("Restarted after unexpected shutdown (6.0.9.17/1)", T0 + timedelta(days=d))
            for d in range(10)
        ],
    )
    assert run(Context(logs=logs), "STB-001")


def test_stb003_stb004_stb005():
    now = datetime(2026, 11, 20, tzinfo=UTC)
    h = events.History(
        [],
        [],
        [events.Shutdown(now - timedelta(days=2), "unexpected")],
        [now - timedelta(days=1)],
        None,
        None,
    )
    ctx = Context(history=h, now=now)
    assert run(ctx, "STB-003") and run(ctx, "STB-004")
    assert not run(Context(history=events.History([], [], [], [], None, None), now=now), "STB-003")
    crashes = crash_xml(5)
    assert run(Context(history=crashes, sysinfo={"local_dumps": None}), "STB-005")
    assert not run(
        Context(history=crashes, sysinfo={"local_dumps": {"folder": "C:\\D"}}), "STB-005"
    )


# --- storage rules ----------------------------------------------------------------------


def folders(*specs):
    return {
        str(i): {
            "values": {"name": n, "path": p, "limitsize": 1, "archmb": int(gb * 1024)},
            "keys": {},
        }
        for i, (n, p, gb) in enumerate(specs)
    }


def test_sto001_caps():
    vol = {"volumes": [{"drive": "E:", "size_gb": 1000, "free_gb": 100}]}
    over = bi_with(folders=folders(("New", "E:\\New", 900), ("Stored", "E:\\S", 200)))
    tight = bi_with(folders=folders(("New", "E:\\New", 960)))
    fine = bi_with(folders=folders(("New", "E:\\New", 800)))
    assert run(Context(bi=over, sysinfo=vol), "STO-001")[0].severity.label == "high"
    assert run(Context(bi=tight, sysinfo=vol), "STO-001")[0].severity.label == "low"
    assert not run(Context(bi=fine, sysinfo=vol), "STO-001")


def test_sto002_to_sto004():
    on_c = bi_with(folders=folders(("New", "C:\\BI\\New", 100)))
    on_e = bi_with(folders=folders(("New", "E:\\New", 100)))
    assert run(Context(bi=on_c, sysinfo={"system_drive": "C:"}), "STO-002")
    assert not run(Context(bi=on_e, sysinfo={"system_drive": "C:"}), "STO-002")
    bad = {"physical_disks": [{"name": "Disk", "health": "Warning"}]}
    assert run(Context(sysinfo=bad), "STO-003")
    assert not run(Context(sysinfo={"physical_disks": [{"health": "Healthy"}]}), "STO-003")
    nolimit = bi_with(folders={"0": {"values": {"name": "New", "path": "E:\\New"}, "keys": {}}})
    full = {"volumes": [{"drive": "E:", "size_gb": 1000, "free_gb": 10}]}
    assert run(Context(bi=nolimit, sysinfo=full), "STO-004")
    assert not run(Context(bi=on_e, sysinfo=full), "STO-004")


# --- security rules ----------------------------------------------------------------------


def test_sec001_and_sec005():
    exposed = bi_with(
        server={"enable": 1, "port": 81, "ip": "203.0.113.5:81", "https": 0, "authenticate": 1}
    )
    https = bi_with(server={"enable": 1, "port": 81, "ip": "203.0.113.5:81", "https": 1})
    noauth = bi_with(server={"enable": 1, "port": 81, "authenticate": 0})
    assert run(Context(bi=exposed), "SEC-001") and not run(Context(bi=https), "SEC-001")
    assert run(Context(bi=noauth), "SEC-005") and not run(Context(bi=exposed), "SEC-005")


def test_sec002_firewall():
    pub = {"firewall_rules": [{"name": "BI", "action": "Allow", "profile": "Public"}]}
    priv = {"firewall_rules": [{"name": "BI", "action": "Allow", "profile": "Private"}]}
    assert run(Context(sysinfo=pub), "SEC-002") and not run(Context(sysinfo=priv), "SEC-002")


def test_sec003_remote_admin():
    found = run(Context(sysinfo={"listening": [{"port": 3389}, {"port": 16992}]}), "SEC-003")
    assert {f.subject for f in found} == {"Remote Desktop", "Intel AMT"}
    assert not run(Context(sysinfo={"listening": [{"port": 81}]}), "SEC-003")


def test_sec004_update():
    bi = bi_with()
    newer = logs_with("a", messages=[("Version 6.1.6.1 is now available.", T0)])
    older = logs_with("a", messages=[("Version 6.0.9.1 is now available.", T0)])
    assert run(Context(bi=bi, logs=newer), "SEC-004")[0].severity.label == "medium"
    assert not run(Context(bi=bi, logs=older), "SEC-004")
    sec = logs_with(
        "a", messages=[("Version 6.1.6.1 is now available.", T0), ("Critical Security Updates", T0)]
    )
    assert run(Context(bi=bi, logs=sec), "SEC-004")[0].severity.label == "high"


# --- system rules ------------------------------------------------------------------------


def test_sys001_location():
    tz = {"timezone": {"id": "Eastern Standard Time", "utc_offset_minutes": -300}}
    default = bi_with(options={"latitude": 39.81, "longitude": -98.56})
    nyc = bi_with(options={"latitude": 40.71, "longitude": -74.0})
    assert run(Context(bi=default, sysinfo=tz), "SYS-001")
    assert not run(Context(bi=nyc, sysinfo=tz), "SYS-001")


def test_sys002_sleep():
    assert run(Context(sysinfo={"power": {"sleep_after_ac_seconds": 1800}}), "SYS-002")
    assert not run(Context(sysinfo={"power": {"sleep_after_ac_seconds": 0}}), "SYS-002")


def test_sys003_defender():
    bi = bi_with(folders=folders(("New", "E:\\New", 100)))
    missing = {"defender": {"exclusion_paths": [], "exclusion_processes": []}}
    covered = {"defender": {"exclusion_paths": ["E:\\"], "exclusion_processes": ["BlueIris.exe"]}}
    assert run(Context(bi=bi, sysinfo=missing), "SYS-003")
    assert not run(Context(bi=bi, sysinfo=covered), "SYS-003")
    clips = {"clips": {"values": {"db": "C:\\BlueIris\\db"}, "keys": {}}}
    assert model.from_tree({"values": {}, "keys": clips}).db_path == "C:\\BlueIris\\db"
    # The database folder must be excluded too; the program folder need not be.
    with_db = replace(bi, db_path="C:\\BlueIris\\db", install_path="C:\\Program Files\\Blue Iris 5")
    (f,) = run(Context(bi=with_db, sysinfo=covered), "SYS-003")
    assert f.evidence == ["Not excluded: C:\\BlueIris\\db"]
    db_too = {"defender": {**covered["defender"], "exclusion_paths": ["E:\\", "C:\\BlueIris"]}}
    assert not run(Context(bi=with_db, sysinfo=db_too), "SYS-003")


def test_sys004_log():
    assert run(Context(bi=bi_with(options={"LogEnable": 0})), "SYS-004")
    assert not run(Context(bi=bi_with(options={"LogEnable": 1})), "SYS-004")


def test_rules_tolerate_empty_context():
    findings, errors = run_rules(Context())
    assert not errors
    assert findings == []


def test_broken_rule_does_not_stop_scan(monkeypatch):
    from bidoctor.rules import engine

    def boom(ctx):
        raise RuntimeError("x")

    monkeypatch.setitem(REGISTRY, "ZZZ-999", engine.Rule("ZZZ-999", "t", "c", boom))
    _, errors = run_rules(Context())
    assert [e.rule_id for e in errors] == ["ZZZ-999"]


def test_logsummary_folders_and_versions():
    s = logs_with(
        "a",
        messages=[
            ("Delete: nothing to do [898.8/900.0GB, 32.4GB free]", T0),
            ("Restarted after unexpected shutdown (6.0.9.17/1500/240)", T0),
        ],
    )
    assert s.versions_seen == {"6.0.9.17"}
    assert LogSummary().days == 0.0


def _fw(profile, category):
    rules = [{"name": "Blue Iris", "action": "Allow", "profile": profile, "local_port": "81"}]
    nets = [{"category": category, "interface": "Ethernet"}] if category else None
    return Context(sysinfo={"firewall_rules": rules, "network_profiles": nets})


def test_sec002_is_judged_on_the_network_the_pc_is_on():
    (f,) = run(_fw("Any", "Public"), "SEC-002")
    assert (
        f.severity.label == "medium" and "treats the network this PC is on as Public" in f.summary
    )
    assert run(_fw("Any", "Private"), "SEC-002") == []
    (unknown,) = run(_fw("Public", None), "SEC-002")
    assert unknown.severity.label == "low"
    (blocked,) = run(_fw("Private", "Public"), "SEC-002")
    assert "may not reach Blue Iris" in blocked.summary and blocked.key != f.key


def test_sec003_remote_desktop_is_info_and_amt_medium():
    ctx = Context(sysinfo={"listening": [{"port": 3389, "process": "svchost"},
                                         {"port": 16992, "process": "LMS"}]})  # fmt: skip
    sev = {f.subject: f.severity.label for f in run(ctx, "SEC-003")}
    assert sev == {"Remote Desktop": "info", "Intel AMT": "medium"}


def test_sto002_is_info_unless_the_windows_drive_fills_up():
    on_c = bi_with(folders=folders(("New", "C:\\BI\\New", 100)))
    roomy = {"system_drive": "C:", "volumes": [{"drive": "C:", "size_gb": 500, "free_gb": 300}]}
    full = {"system_drive": "C:", "volumes": [{"drive": "C:", "size_gb": 500, "free_gb": 40}]}
    assert run(Context(bi=on_c, sysinfo=roomy), "STO-002")[0].severity.label == "info"
    (f,) = run(Context(bi=on_c, sysinfo=full), "STO-002")
    assert f.severity.label == "low" and "92% full" in f.summary


def test_sys001_compares_blue_iris_with_the_setup_location():
    from bidoctor.core.config import Location
    from bidoctor.rules.system import km_between

    assert 3900 < km_between((40.75, -74.0), (34.1, -118.41)) < 4000  # New York to LA
    bi = bi_with(options={"latitude": "40.75", "longitude": "-74.0"})
    tz = {"timezone": {"id": "Eastern Standard Time", "utc_offset_minutes": -300}}
    near = Config(location=Location(40.71, -74.01, "zip", "10001"))
    far = Config(location=Location(42.36, -71.06, "user"))  # Boston, about 300 km
    assert not run(Context(bi=bi, sysinfo=tz, config=near), "SYS-001")
    (f,) = run(Context(bi=bi, sysinfo=tz, config=far), "SYS-001")
    assert "km from the location given in bi-doctor's setup" in f.summary
    from_bi = Config(location=Location(10.0, 10.0, "blue-iris"))  # copied from Blue Iris itself
    assert not run(Context(bi=bi, sysinfo=tz, config=from_bi), "SYS-001")
