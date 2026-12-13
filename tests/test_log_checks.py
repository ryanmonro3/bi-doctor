"""Log-based checks (STB-007, LOG-001, DB-001, SEC-006, AI-001, AI-002) and the log
parser behind them. Lines use the exact formats seen on a real Blue Iris 6 system
(docs/design/research-0.2.md), with made-up camera names and test addresses."""

import json
from datetime import UTC, datetime, timedelta

from bidoctor.analysis.logsummary import classify_address, summarize
from bidoctor.discovery import bilog, model
from bidoctor.discovery.bilog import LogEntry
from bidoctor.discovery.events import Crash, History
from bidoctor.rules.engine import Context, run_rules

T0 = datetime(2026, 11, 1)
OUTSIDE = "8.8.4.4"  # any public address; must never appear in a finding
AUTH_REASON = '{"auth-exempt":false,"reason":"no matching user/pw"}'


def line(level, when, obj, msg):
    stamp = f"{when:%m/%d/%Y} {when:%I:%M:%S}.{when.microsecond // 1000:03d} {when:%p}"
    stamp = stamp.lstrip("0").replace("/0", "/").replace(" 0", " ")
    return f"{str(level).ljust(2)}\t{stamp}\t{obj.ljust(20)}\t{msg}"


def entries(*rows):
    return [LogEntry(level, when, obj, msg) for level, when, obj, msg in rows]


def run(ctx, rule_id):
    return run_rules(ctx, only=[rule_id])[0]


def bi_with_cams(*names, ai=None):
    cams = {n: {"values": {"shortname": n, "enabled": 1}, "keys": {}} for n in names}
    keys = {"Cameras": {"values": {}, "keys": cams}}
    if ai:
        keys["AI"] = {"values": ai, "keys": {}}
    return model.from_tree({"values": {}, "keys": keys})


# --- parser -----------------------------------------------------------------------


def test_parser_reads_the_research_formats(tmp_path):
    t = datetime(2026, 11, 19, 19, 43, 31, 548000)
    rows = [
        (9, t, "camA", "AI: [Faces] unknown:0% [898,186 939,235] 4012ms"),
        (9, t, "camA", "AI: [Objects] person:93% [786,160 984,527] 4012ms"),
        (9, t + timedelta(minutes=2), "camA", "Trigger: Alert canceled [nothing found] 1298ms"),
        (9, t + timedelta(minutes=3), "camA", "Trigger: Alert confirmed [person:93%]"),
        (1, t, "camA", "AI: error 500"),
        (1, t, "camB", "AI: not responding"),
        (1, t, "AI", "Init ipcam-animal.onnx failed: Exception during initialization: x"),
        (1, t, "AI", "Person processing failed: Detection error: onnxruntime.dll!x"),
        (9, t, "AI", "CodeProject.AI: is online"),
        (0, t, "camA", "HW decode could not start (-12)"),
        (1, t, "camA", "Abandoning deadlocked decoder thread 1 2 3"),
        (2, t, "camB", "Clip: Cannot append; possibly corrupt"),
        (1, t, "camB", "Signal: Out of memory"),
        (2, t, "camA", "AddToBIDB failed 5"),
        (2, t, "App", "live.sem stuck"),
        (1, t, "DB", "DBRegenerate: could not obtain exclusive DB access 1/2/3"),
        (10, t, "viewer", "[::0001]: Login"),
        (10, t, "someone", f"[::ffff:{OUTSIDE}]: Login"),
        (10, t, "viewer", "[::0001]: Logout, 1:08"),
        (10, t, "Server", "[::ffff:192.0.2.20]: Connected"),
        (10, t, "Server", "[::ffff:192.0.2.20]: AuthFailed " + AUTH_REASON),
        (10, t, "Server", f'[::ffff:{OUTSIDE}]: AuthFailed {{"auth-exempt":false}}'),
        (10, t, "Server", '[::]: AuthFailed {"auth-exempt":false}'),
        (0, t, "App", "Started version 6.0.9.17"),
        (2, t, "App", "Restarted after unexpected shutdown (6.0.9.17/1/2)"),
        (0, t, "camA", "Signal: main stream loss"),
        (4, t, "camA", "Signal: restored"),
    ]
    path = tmp_path / "202611.txt"
    path.write_text("\n".join(line(*r) for r in rows) + "\n", encoding="utf-8")
    s = summarize(bilog.read_log(path))

    checks = s.ai_checks["camA"]
    assert [(c.ms, c.found) for c in checks] == [(4012, True), (1298, False)]  # Faces+Objects = 1
    assert sorted(i.kind for i in s.ai_errors) == [
        "detection_failed",
        "error",
        "model_failed",
        "not_responding",
    ]
    assert {(i.obj, i.kind) for i in s.decoder_issues} == {
        ("camA", "hw_decode_failed"),
        ("camA", "decoder_deadlock"),
        ("camB", "clip_corrupt"),
        ("camB", "out_of_memory"),
    }
    assert sorted(i.kind for i in s.db_issues) == [
        "add_failed",
        "live_sem_stuck",
        "no_exclusive_access",
    ]
    assert sorted((x.ok, x.where) for x in s.logins) == [
        (False, "local network"),
        (False, "outside"),
        (False, "unknown"),
        (True, "outside"),
        (True, "this PC"),
    ]
    assert len(s.starts) == 2 and len(s.restarts) == 1
    assert len(s.signal["camA"].losses) == 1 and len(s.signal["camA"].restores) == 1


def test_classify_address():
    assert classify_address("::0001") == "this PC"
    assert classify_address("::ffff:127.0.0.1") == "this PC"
    assert classify_address("::ffff:192.0.2.21") == "local network"
    assert classify_address("::ffff:198.51.100.5") == "local network"
    assert classify_address("fe80::1") == "local network"
    assert classify_address(f"::ffff:{OUTSIDE}") == "outside"
    assert classify_address("::") == "unknown"
    assert classify_address("not an address") == "unknown"


# --- STB-007 ----------------------------------------------------------------------


def crash(t):
    return Crash(t, "6.0.9.17", "BlueIris.exe", "c0000005", "d36ab2", None)


def test_stb007_finds_the_camera_whose_dropouts_crashes_follow():
    rows = [(0, T0, "App", "Started version 6.0.9.17")]
    crashes = []
    # gate: 40 losses, 3 hours apart; 8 of them followed by a crash 2-6 s later.
    for k in range(1, 41):
        t = T0 + timedelta(hours=3 * k)
        rows.append((0, t, "gate", "Signal: main stream loss"))
        if k <= 8:
            crashes.append(t + timedelta(seconds=2 + k % 5))
    # deck: crashes 3 s after a reconnect, 6 times.
    for k in range(1, 7):
        t = T0 + timedelta(days=k, minutes=17)
        rows.append((4, t, "deck", "Signal: restored"))
        crashes.append(t + timedelta(seconds=3))
    # busy: drops every 20 s for 20 days, so crashes land after it by chance.
    for k in range(0, 20 * 24 * 180):
        rows.append(
            (0, T0 + timedelta(minutes=5, seconds=20 * k), "busy", "Signal: main stream loss")
        )
    # startup: reconnects 30 s after Blue Iris starts, crash 5 s later: not counted.
    for k in range(1, 7):
        start = T0 + timedelta(days=k, hours=9)
        rows.append((0, start, "App", "Started version 6.0.9.17"))
        rows.append((4, start + timedelta(seconds=30), "startup", "Signal: restored"))
        crashes.append(start + timedelta(seconds=35))
    rows.append((0, T0 + timedelta(days=20), "App", "end of log"))
    logs = summarize(entries(*sorted(rows, key=lambda r: r[1])))
    history = History([crash(c.replace(tzinfo=UTC)) for c in crashes], [], [], [], None, None)
    bi = bi_with_cams("gate", "deck", "busy", "startup")
    ctx = Context(
        bi=bi, logs=logs, history=history, tz=UTC, now=(T0 + timedelta(days=20)).replace(tzinfo=UTC)
    )
    found = {f.subject: f for f in run(ctx, "STB-007")}
    assert set(found) == {"gate", "deck"}
    gate = " ".join(found["gate"].evidence)
    assert "After a stream loss: 8; after a reconnect: 0" in gate
    assert "from 2 to 6 s" in gate
    assert "After a stream loss: 0; after a reconnect: 6" in " ".join(found["deck"].evidence)
    assert found["gate"].summary.startswith("8 of 20 Blue Iris crashes")  # 8 + 6 + 6

    # Thresholds: asking for more crashes per camera hides deck.
    from bidoctor.core.config import Config

    cfg = Config.from_dict({"rules": {"STB-007": {"thresholds": {"min_crashes": 7}}}})
    ctx.config = cfg
    assert {f.subject for f in run(ctx, "STB-007")} == {"gate"}


def test_stb007_needs_crashes_and_logs():
    logs = summarize(entries((0, T0, "gate", "Signal: main stream loss")))
    assert run(Context(logs=logs), "STB-007") == []
    assert run(Context(history=History([], [], [], [], None, None)), "STB-007") == []


# --- STB-006 (System log, from the Windows data script) -------------------------------


NOW = datetime(2026, 11, 20, tzinfo=UTC)


def sys_event(kind, minutes_before_now):
    t = NOW - timedelta(minutes=minutes_before_now)
    return {"kind": kind, "provider": "x", "id": 1, "level": 2, "time": t.isoformat()}


def stb006(events, crashes=()):
    history = History([crash(NOW - timedelta(minutes=m)) for m in crashes], [], [], [], None, None)
    ctx = Context(sysinfo={"system_events": events}, history=history, now=NOW)
    return run(ctx, "STB-006")


def test_stb006_severity_by_kind_and_events_before_crashes():
    (f,) = stb006([sys_event("hardware_error", 60)])
    assert f.severity.label == "high" and "WHEA-Logger" in " ".join(f.fix)
    # A driver reset 2 minutes before a crash, another one not near any crash.
    (f,) = stb006([sys_event("display_reset", 62), sys_event("display_reset", 600)], crashes=[60])
    assert f.severity.label == "medium"
    assert (
        "Graphics driver resets (Display 4101): 2 in the last 30 days, 1 followed by a "
        "Blue Iris crash within 5 minutes" in f.evidence
    )
    (f,) = stb006([sys_event("disk_error", 10)])
    assert f.severity.label == "medium" and "STO-003" in " ".join(f.fix)


def test_stb006_corrected_errors_need_a_count_and_old_events_are_ignored():
    assert stb006([sys_event("hardware_corrected", m) for m in range(9)]) == []
    (f,) = stb006([sys_event("hardware_corrected", m) for m in range(10)])
    assert f.severity.label == "low"
    assert stb006([sys_event("display_reset", 31 * 24 * 60)]) == []  # over 30 days ago
    assert stb006([{"kind": "display_reset", "time": "not a time"}]) == []
    assert stb006([]) == []


def test_stb006_section_from_the_script_is_a_list():
    from bidoctor.discovery.sysinfo import normalize

    # ConvertTo-Json turns one event into an object and none into null.
    one = normalize({"system_events": sys_event("disk_error", 5)})
    assert isinstance(one["system_events"], list) and len(one["system_events"]) == 1
    assert normalize({"system_events": None})["system_events"] == []
    # Seen live: a section with no output at all comes back as {} from Windows PowerShell.
    assert normalize({"system_events": {}})["system_events"] == []
    assert normalize({"firewall_rules": [{}]})["firewall_rules"] == []


# --- DB-001 -----------------------------------------------------------------------


def db_logs(last_error_days_before_end, end_days=20):
    rows = [(0, T0, "App", "start")]
    err = T0 + timedelta(days=end_days - last_error_days_before_end)
    rows += [(2, err - timedelta(minutes=k), "camA", "AddToBIDB failed 5") for k in range(5)]
    rows.append((2, err, "App", "live.sem stuck"))
    rows.append((0, T0 + timedelta(days=end_days), "App", "end"))
    return summarize(entries(*rows))


def test_db001_ongoing_is_high_and_old_is_medium():
    (f,) = run(Context(logs=db_logs(0.5)), "DB-001")
    assert f.severity.label == "high" and "still happening" in f.summary
    assert "AddToBIDB failed" in " ".join(f.evidence)
    (f,) = run(Context(logs=db_logs(10)), "DB-001")
    assert f.severity.label == "medium"
    assert "Not seen in the last 10 days" in f.evidence
    assert run(Context(logs=db_logs(35, end_days=40)), "DB-001") == []  # over 30 days ago


# --- SEC-006 ----------------------------------------------------------------------


def login_logs(outside=0, local=0):
    rows = [(0, T0, "App", "start")]
    for k in range(outside):
        rows.append(
            (10, T0 + timedelta(hours=k + 1), "Server", f"[::ffff:{OUTSIDE}]: AuthFailed {{}}")
        )
    for k in range(local):
        rows.append(
            (10, T0 + timedelta(hours=k + 1), "Server", "[::ffff:192.0.2.20]: AuthFailed {}")
        )
    rows.append((10, T0 + timedelta(hours=2), "viewer", "[::0001]: Login"))
    rows.append((0, T0 + timedelta(days=2), "App", "end"))
    return summarize(entries(*rows))


def test_sec006_counts_by_where_and_never_shows_addresses():
    (f,) = run(Context(logs=login_logs(outside=1)), "SEC-006")
    assert f.severity.label == "medium"
    (f,) = run(Context(logs=login_logs(outside=10, local=2)), "SEC-006")
    assert f.severity.label == "high"
    assert "Failed logins: outside 10, local network 2" in f.evidence
    text = json.dumps(f.to_dict())
    assert OUTSIDE not in text and "192.0.2" not in text
    (f,) = run(Context(logs=login_logs(local=3)), "SEC-006")
    assert f.severity.label == "low" and "old saved password" in f.summary
    assert run(Context(logs=login_logs(local=2)), "SEC-006") == []


def test_sec006_mentions_auto_ban():
    tree = {"values": {}, "keys": {"server": {"values": {"autoban": 0}, "keys": {}}}}
    bi = model.from_tree(tree)
    (f,) = run(Context(bi=bi, logs=login_logs(outside=1)), "SEC-006")
    assert "Blue Iris does not ban addresses after failed logins" in f.evidence


# --- LOG-001 ----------------------------------------------------------------------


def issue_logs(*rows):
    return summarize(
        entries((0, T0, "App", "start"), *rows, (0, T0 + timedelta(days=5), "App", "end"))
    )


def test_log001_per_camera_with_severity_by_recording_errors():
    t = T0 + timedelta(days=1)
    one = issue_logs((2, t, "camB", "Clip: Cannot append; possibly corrupt"))
    (f,) = run(Context(logs=one), "LOG-001")
    assert f.severity.label == "low" and f.subject == "camB"
    assert f.summary.startswith("Blue Iris logged 1 decoder or recording error ")
    three = issue_logs(
        *[
            (2, t + timedelta(hours=k), "camB", "Clip: Cannot append; possibly corrupt")
            for k in range(3)
        ]
    )
    (f,) = run(Context(logs=three), "LOG-001")
    assert f.severity.label == "medium"
    hw = issue_logs((0, t, "camA", "HW decode could not start (-12)"))
    (f,) = run(Context(logs=hw), "LOG-001")
    assert f.severity.label == "low" and "graphics driver" in " ".join(f.fix)


def test_log001_ignores_recordings_cut_short_by_a_crash():
    # Seen live: every "possibly corrupt" line came within a minute after Blue Iris
    # restarted from a crash, for each camera that was recording.
    t = T0 + timedelta(days=1)
    restart = (2, t, "App", "Restarted after unexpected shutdown (6.0.9.17/1/2)")
    cut = [(2, t + timedelta(seconds=20), cam, "Clip: Cannot append; possibly corrupt")
           for cam in ("camA", "camB", "camC")]  # fmt: skip
    assert run(Context(logs=issue_logs(restart, *cut)), "LOG-001") == []
    later = (2, t + timedelta(hours=3), "camA", "Clip: Cannot append; possibly corrupt")
    (f,) = run(Context(logs=issue_logs(restart, *cut, later)), "LOG-001")
    assert f.subject == "camA" and f.summary.startswith("Blue Iris logged 1 ")


# --- AI-001 and AI-002 --------------------------------------------------------------


AI_SETTINGS = {
    "primarymodel": "yolov10m.onnx",
    "gpuname": "Example GPU",
    "deepstack_ip": "192.0.2.5",  # an old remote AI server: must never be shown
    "deepstack_port": 32168,
}


def ai_logs(ms, n=25, cam="camA"):
    rows = [(0, T0, "App", "start")]
    for k in range(n):
        rows.append(
            (9, T0 + timedelta(hours=k + 1), cam, f"AI: [Objects] person:90% [1,2 3,4] {ms}ms")
        )
    rows.append((0, T0 + timedelta(days=3), "App", "end"))
    return summarize(entries(*rows))


def test_ai001_slow_checks_per_camera():
    bi = bi_with_cams("camA", ai=AI_SETTINGS)
    assert run(Context(bi=bi, logs=ai_logs(1500)), "AI-001") == []
    assert run(Context(bi=bi, logs=ai_logs(3000, n=10)), "AI-001") == []  # too few checks
    (f,) = run(Context(bi=bi, logs=ai_logs(3000)), "AI-001")
    assert f.severity.label == "low" and f.subject == "camA"
    assert "Model yolov10m.onnx on Example GPU" in f.evidence
    assert "192.0.2.5" not in json.dumps(f.to_dict()) and "32168" not in json.dumps(f.to_dict())
    (f,) = run(Context(bi=bi, logs=ai_logs(5000)), "AI-001")
    assert f.severity.label == "medium"


def test_ai002_errors():
    def logs(hours_before_end):
        end = T0 + timedelta(days=3)
        return summarize(
            entries(
                (0, T0, "App", "start"),
                (1, end - timedelta(hours=hours_before_end), "camA", "AI: not responding"),
                (1, end - timedelta(hours=hours_before_end), "AI", "Init x.onnx failed: y"),
                (0, end, "App", "end"),
            )
        )

    (f,) = run(Context(logs=logs(2)), "AI-002")
    assert f.severity.label == "medium"
    assert f.evidence[0] == "A model failed to load: 1"
    assert not any("did not respond" in e for e in f.evidence)  # AI-004's
    (f,) = run(Context(logs=logs(48)), "AI-002")
    assert f.severity.label == "low"
