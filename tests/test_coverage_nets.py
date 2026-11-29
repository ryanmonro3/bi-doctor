"""Coverage safety nets: a check that had nothing it could read says so ("not checked")
instead of looking clear: no AI activity in the log, or camera lines in a format
bi-doctor does not recognise."""

from datetime import datetime, timedelta

from bidoctor.analysis.logsummary import summarize
from bidoctor.discovery import model
from bidoctor.discovery.bilog import LogEntry
from bidoctor.rules.coverage import unevaluated
from bidoctor.rules.engine import Context

T0 = datetime(2026, 11, 1)
CAMERA_CHECKS = ("NET-001", "NET-005", "NET-006", "NET-007", "CAM-003", "STB-007", "AI-001")


def bi(*names):
    cams = {n: {"values": {"shortname": n, "enabled": 1}, "keys": {}} for n in names}
    return model.from_tree({"values": {}, "keys": {"Cameras": {"values": {}, "keys": cams}}})


def log(*lines: tuple[str, str], n: int = 1, days: int = 20):
    """Each (object, message) line ``n`` times, spread over ``days`` days."""
    entries = [LogEntry(0, T0, "App", "Started version 6.1.6.5"),
               LogEntry(0, T0 + timedelta(days=days), "App", "end")]  # fmt: skip
    for i in range(n):
        when = T0 + timedelta(days=days) * (i / max(n, 1))
        entries += [LogEntry(0, when, obj, msg) for obj, msg in lines]
    return summarize(entries)


def test_known_camera_lines_are_counted_per_object():
    s = log(("gate", "Signal: network retry"), ("gate", "Unbekannte Meldung"), ("App", "x"), n=3)
    assert s.lines_by_object["gate"] == 6 and s.known_by_object["gate"] == 3
    assert s.known_by_object.get("App", 0) == 0


def test_no_ai_activity_means_the_ai_checks_did_not_look():
    ctx = Context(bi=bi("gate"), logs=log(("gate", "Signal: network retry"), n=300))
    missing = unevaluated(ctx)
    assert "separate AI server" in missing["AI-001"] and "AI is off" in missing["AI-002"]
    with_ai = log(("gate", "Signal: network retry"), ("gate", "Trigger: Alert canceled [nothing "
                                                               "found] 900ms"), n=300)  # fmt: skip
    assert "AI-001" not in unevaluated(Context(bi=bi("gate"), logs=with_ai))
    errors_only = log(("gate", "Signal: network retry"), ("AI", "Analysis failed: x"), n=300)
    assert "AI-002" not in unevaluated(Context(bi=bi("gate"), logs=errors_only))


def test_ai_activity_older_than_the_window_does_not_count():
    old = [LogEntry(0, T0, "gate", "Trigger: Alert canceled [nothing found] 900ms")]
    recent = [LogEntry(0, T0 + timedelta(days=40 + i / 10), "gate", "Signal: network retry")
              for i in range(300)]  # fmt: skip
    ctx = Context(bi=bi("gate"), logs=summarize(old + recent))
    assert "AI-001" in unevaluated(ctx)


def test_camera_lines_in_an_unknown_format_mean_the_camera_checks_did_not_look():
    foreign = log(("gate", "Signal: perte du flux principal"), ("gate", "Signal perdu"), n=10)
    assert all(r not in unevaluated(Context(bi=bi("gate"), logs=foreign)) for r in ("NET-001",))
    unknown = log(("gate", "Verbindung verloren"), ("gate", "Bewegung erkannt"), n=150)
    missing = unevaluated(Context(bi=bi("gate"), logs=unknown))
    for rule_id in CAMERA_CHECKS:
        assert "format bi-doctor does not recognise" in missing[rule_id], rule_id
    assert "DB-001" not in missing and "SEC-004" not in missing  # App/DB lines, not camera


def test_a_known_format_or_too_few_lines_is_not_flagged():
    known = log(("gate", "Trigger: Motion,Zone A"), ("gate", "Verbindung verloren"), n=150)
    assert "NET-001" not in unevaluated(Context(bi=bi("gate"), logs=known))  # 50% known
    few = log(("gate", "Verbindung verloren"), n=150)  # 150 lines: too few to judge
    assert "NET-001" not in unevaluated(Context(bi=bi("gate"), logs=few))
    no_cameras = log(("gate", "Verbindung verloren"), n=300)
    assert "NET-001" not in unevaluated(Context(logs=no_cameras))  # no camera list


def test_a_quiet_healthy_log_is_not_flagged():
    # A wired system with no stream losses still logs motion triggers and housekeeping.
    quiet = log(("gate", "Trigger: Motion,Zone A"), ("gate", "DeleteFile OK: E:\\New\\x.bvr"),
                ("gate", "Trigger: Alert canceled [nothing found] 700ms"), n=200)  # fmt: skip
    missing = unevaluated(Context(bi=bi("gate"), logs=quiet))
    # (STB-007 is also missing the Windows history in this test; that is another reason.)
    assert not any(
        "format" in missing.get(r, "") or "AI" in missing.get(r, "") for r in CAMERA_CHECKS
    )
