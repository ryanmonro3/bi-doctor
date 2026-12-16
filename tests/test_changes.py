"""Before and after a change (0.6): analysis/changes.py, TRD-006, `bidoctor compare` and the
dashboard's "What changed" data, on synthetic monitor stores."""

import json
from datetime import datetime

import pytest

from bidoctor.analysis.changes import (
    change_points,
    changes_report,
    compare_at,
    describe,
    window_days,
)
from bidoctor.analysis.trends import load_history
from bidoctor.monitor.store import DAY, Event
from bidoctor.rules.coverage import unevaluated
from bidoctor.rules.engine import Context
from test_checks_05 import NOW
from test_rules import bi_with, camera, run
from test_trends import ctx, hourly, st  # noqa: F401 - the store fixture

UPDATE = NOW - 8 * DAY


def started(version, ts):
    return Event(ts, "bilog", "bi_started", "", {"version": version, "object": "App"})


def two_versions(st):  # noqa: F811
    st.write([], [started("6.1.6.2", NOW - 20 * DAY), started("6.1.6.3", UPDATE)])


def after(h, value_after, value_before):
    """h hours ago: the value before the update (8 days ago) or after it."""
    return value_after if h <= 8 * 24 else value_before


# --- change points ----------------------------------------------------------------------


def test_change_points_updates_settings_notes_and_the_noise_left_out(st):  # noqa: F811
    st.write([], [
        started("6.1.6.2", NOW - 20 * DAY),
        started("6.1.6.2", NOW - 12 * DAY),  # a restart, not an update
        started("6.1.6.3", NOW - 8 * DAY),
        Event(NOW - 8 * DAY + 600, "settings", "settings_changed", "",
              {"changes": [{"path": "version"}]}),  # the update's own
        Event(NOW - 6 * DAY, "settings", "settings_changed", "",
              {"changes": [{"path": "ai/catalogpending"}, {"path": "server/port"}]}),
        Event(NOW - 5 * DAY, "settings", "sysinfo_changed", "",
              {"changes": [{"path": "gpus"}, {"path": "os/commit_limit_gb"}]}),  # noise
        Event(NOW - 4 * DAY, "settings", "sysinfo_changed", "",
              {"changes": [{"path": "listening"}]}),
    ])  # fmt: skip
    st.add_note("moved the access point", NOW - 8 * DAY + 3000)  # within 2 hours of the update
    st.add_note("new cable " + "x" * 200, NOW - 2 * DAY)
    points = change_points(st, NOW - 30 * DAY, NOW)
    assert [p.kinds for p in points] == [["update", "note"], ["settings"], ["windows"], ["note"]]
    assert points[0].label.startswith("Blue Iris 6.1.6.2 to 6.1.6.3; Note: moved the access point")
    assert points[0].to_version == "6.1.6.3"
    assert "ai/catalogpending, server/port" in points[1].label
    assert "listening" in points[2].label and "gpus" not in points[2].label
    assert len(points[3].label) <= 80 and points[3].label.endswith("…")
    assert change_points(st, NOW - 3 * DAY, NOW)[0].kinds == ["note"]  # only those in range


def test_the_window_is_whole_days_the_same_on_both_sides():
    first, end = NOW - 21 * DAY, NOW
    assert window_days(NOW - 8 * DAY, first, end) == 7
    assert window_days(NOW - 3 * DAY, first, end) == 3  # only 3 days since
    assert window_days(first + 4 * DAY + 100, first, end) == 4  # only 4 days before
    assert window_days(NOW - 3600, first, end) == 0


# --- the comparison ---------------------------------------------------------------------


def test_compare_at_finds_what_moved_and_what_did_not(st):  # noqa: F811
    two_versions(st)
    hourly(st, "api", "camera:gate", "fps", lambda h: after(h, 8.0, 15.0), roll=False)
    hourly(st, "api", "camera:pool", "fps", lambda h: 15.0, roll=False)
    hourly(st, "bilog", "camera:gate", "ai_ms", lambda h: after(h, 900.0, 500.0), roll=False)
    hourly(st, "ping", "camera:gate", "loss_pct", lambda h: 0.0)
    st.write([], [Event(UPDATE + 3 * DAY + i, "winevents", "crash", "", {}) for i in range(3)])
    first = st.first_hourly_ts()
    h = load_history(st, UPDATE - 7 * DAY, NOW)
    crashes = [e.ts for e in st.events("crash")]
    r = compare_at(h, UPDATE, first, NOW, crashes)
    assert r["window_days"] == 7 and (r["crashes_before"], r["crashes_after"]) == (0, 3)
    verdicts = {(x["subject"], x["metric"]): x["verdict"] for x in r["rows"]}
    assert verdicts == {("camera:gate", "fps"): "worse", ("camera:gate", "ai_ms"): "worse"}
    assert r["same"] == 2 and r["rows"][0]["change_pct"] in (-47, 80)  # the biggest first
    assert describe(r["rows"][0], "Gate").startswith("Gate, ")


def test_compare_at_too_soon_and_not_enough_before(st):  # noqa: F811
    hourly(st, "api", "camera:gate", "fps", lambda h: 8.0 if h <= 24 else 15.0)
    first = st.first_hourly_ts()
    h = load_history(st, NOW - 22 * DAY, NOW)
    soon = compare_at(h, NOW - 20 * 3600, first, NOW, [])
    assert soon["window_days"] == 0 and soon["rows"] == []
    early = compare_at(h, first + DAY + 100, first, NOW, [])  # a day of data before it
    assert early["window_days"] < 2 and early["rows"] == []


def test_changes_report_newest_first_with_a_label_and_version(st):  # noqa: F811
    two_versions(st)
    st.add_note("check the cable", NOW - 3 * DAY)
    hourly(st, "api", "camera:gate", "fps", lambda h: after(h, 8.0, 15.0))
    out = changes_report(st, NOW - 30 * DAY, NOW)
    assert [c["kinds"] for c in out] == [["note"], ["update"]]
    assert out[1]["version"] == "6.1.6.3" and out[1]["window_days"] == 7
    assert out[0]["window_days"] == 2 and out[0]["rows"] == []  # whole days: 3 less an hour


# --- TRD-006 ----------------------------------------------------------------------------


def test_trd006_worse_after_an_update(st):  # noqa: F811
    two_versions(st)
    hourly(st, "api", "camera:gate", "fps", lambda h: after(h, 8.0, 15.0), roll=False)
    hourly(st, "bilog", "camera:gate", "ai_ms", lambda h: after(h, 900.0, 500.0))
    (f,) = run(ctx(st, bi=bi_with(camera("gate"))), "TRD-006")
    assert (
        f.severity.label == "low" and f.subject == "6.1.6.3" and f.key == "TRD-006@update:6.1.6.3"
    )
    assert "2 things got worse" in f.summary and "timing, not proof" in f.summary
    assert any("frame rate" in e for e in f.evidence)


def test_trd006_crashes_after_are_medium_and_a_better_week_is_nothing(st):  # noqa: F811
    two_versions(st)
    hourly(st, "api", "camera:gate", "fps", lambda h: after(h, 15.0, 8.0))  # better after
    assert run(ctx(st, bi=bi_with(camera("gate"))), "TRD-006") == []
    st.write([], [Event(UPDATE + DAY * (i + 1), "winevents", "crash", "", {}) for i in range(3)])
    (f,) = run(ctx(st, bi=bi_with(camera("gate"))), "TRD-006")
    assert f.severity.label == "medium" and "crashes went from 0 to 3" in f.summary


def test_trd006_needs_history_and_a_recent_update(st):  # noqa: F811
    st.write([], [started("6.1.6.2", NOW - 40 * DAY), started("6.1.6.3", NOW - 30 * DAY)])
    hourly(st, "api", "camera:gate", "fps", lambda h: 8.0 if h <= 30 * 24 else 15.0, days=40)
    assert run(ctx(st), "TRD-006") == []  # 30 days ago: outside the 14
    assert "TRD-006" in unevaluated(Context())  # no store: not checked


# --- the dashboard document and the command ---------------------------------------------


def test_the_dashboard_document_has_changes(st):  # noqa: F811
    from bidoctor.dashboard.data import build

    two_versions(st)
    hourly(st, "api", "camera:gate", "fps", lambda h: after(h, 8.0, 15.0))
    doc = build(st, now=NOW)
    (c,) = doc["changes"]
    assert c["kinds"] == ["update"] and c["window_days"] == 7
    assert c["rows"][0]["subject"] == "camera:gate" and c["rows"][0]["verdict"] == "worse"
    json.dumps(doc, allow_nan=False)  # still plain JSON


def test_compare_command(tmp_path, monkeypatch, capsys):
    from bidoctor.cli.compare_cmd import parse_at
    from bidoctor.cli.main import main
    from bidoctor.monitor.store import Store

    assert parse_at("2026-12-01 14:30").minute == 30 and parse_at("2026-12-01").hour == 0
    with pytest.raises(ValueError):
        parse_at("last tuesday")
    monkeypatch.setenv("BIDOCTOR_HOME", str(tmp_path))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "user"))
    assert main(["compare"]) == 1  # no monitor data
    assert "no data yet" in capsys.readouterr().err
    (tmp_path / "data").mkdir()
    with Store(tmp_path / "data" / "monitor.db", free_bytes=lambda: 10 << 30) as s:
        two_versions(s)
        hourly(s, "api", "camera:gate", "fps", lambda h: after(h, 8.0, 15.0))
    assert main(["compare"]) == 0
    out = capsys.readouterr().out
    assert "Blue Iris 6.1.6.2 to 6.1.6.3" in out and "1 worse" in out
    assert main(["compare", "--at", "garbage"]) == 2
    at = datetime.fromtimestamp(UPDATE).strftime("%Y-%m-%d %H:%M")
    assert main(["compare", "--at", at, "--json"]) == 0
    (r,) = json.loads(capsys.readouterr().out)
    assert r["window_days"] == 7 and r["rows"][0]["metric"] == "fps"
