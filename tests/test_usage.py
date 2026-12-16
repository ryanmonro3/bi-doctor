"""How often each check opened (0.6), "Was this finding wrong?" and the app's findings data."""

import pytest

from bidoctor.analysis.usage import usage_counts, usage_line
from bidoctor.monitor.store import DAY, Event, Store
from bidoctor.rules.engine import ISSUE_BASE, wrong_finding_url

NOW = 1_800_000_000


@pytest.fixture
def st(tmp_path):
    with Store(tmp_path / "monitor.db", free_bytes=lambda: 10 << 30) as s:
        yield s


def opened(ts, key, rule):
    return Event(ts, "findings", "finding_opened", key, {"rule_id": rule, "severity": "low"})


def resolved(ts, key, rule):
    return Event(ts, "findings", "finding_resolved", key, {"rule_id": rule})


def item(key, rule, severity="low", muted=False):
    return {
        "key": key,
        "rule_id": rule,
        "subject": key.split("@")[-1],
        "title": "t",
        "severity": severity,
        "muted": muted,
    }


def test_usage_counts_openings_days_open_and_what_is_open_now(st):
    d = DAY
    a = item("NET-003@camera:a", "NET-003")
    b = item("NET-003@camera:b", "NET-003")
    sec = item("SEC-001", "SEC-001")
    st.write(
        [],
        [opened(NOW - 40 * d, "OLD-001", "OLD-001"), resolved(NOW - 35 * d, "OLD-001", "OLD-001")],
    )
    st.update_findings([a], NOW - 20 * d)  # opens
    st.update_findings([], NOW - 18 * d)  # resolves: 2 days
    st.update_findings([a], NOW - 10 * d)  # comes back
    st.update_findings([], NOW - 9 * d)  # resolves: 1 day
    st.update_findings([b], NOW - 5 * d)  # opens, and stays open
    st.update_findings([b, sec], NOW - 3 * d)
    st.update_findings([b, sec], NOW - 3600)
    rows = {r["rule_id"]: r for r in usage_counts(st, NOW)}
    n = rows["NET-003"]
    assert (n["opened"], n["findings"], n["open_now"]) == (3, 2, 1)
    assert n["days_open"] == pytest.approx(2 + 1 + 5)
    assert rows["SEC-001"]["opened"] == 1 and rows["SEC-001"]["days_open"] == pytest.approx(3)
    assert "OLD-001" not in rows  # before the 30 days
    assert list(rows)[0] == "NET-003"  # most opened first
    assert usage_line(n) == "NET-003: opened 3 times, 8 days open in all"


def test_usage_counts_muted_now_and_empty(st):
    assert usage_counts(st, NOW) == []
    st.update_findings([item("NET-003@camera:a", "NET-003", "medium", muted=True)], NOW - DAY)
    (r,) = usage_counts(st, NOW)
    assert r["muted_now"] == 1 and usage_line(r).endswith("1 muted now")


def test_the_wrong_finding_link_has_only_the_check_id():
    assert wrong_finding_url("NET-001") == f"{ISSUE_BASE}&title=Wrong+finding%3A+NET-001"
    for bad in ("Pool Cam", "<script>", "net-001", "NET-1", ""):
        assert wrong_finding_url(bad) == ISSUE_BASE


def test_monitor_status_json_has_usage(tmp_path, monkeypatch, capsys):
    import json
    import time

    from bidoctor.cli.main import main

    monkeypatch.setenv("BIDOCTOR_HOME", str(tmp_path))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "user"))
    (tmp_path / "data").mkdir()
    now = int(time.time())
    with Store(tmp_path / "data" / "monitor.db", free_bytes=lambda: 10 << 30) as s:
        s.write([], [opened(now - DAY, "NET-003@camera:a", "NET-003")])
    main(["monitor", "status", "--json"])
    assert json.loads(capsys.readouterr().out)["usage"][0]["rule_id"] == "NET-003"


def test_the_status_text_lists_the_top_checks(capsys):
    from bidoctor.cli.monitor_cmd import _print_usage

    rows = [
        {"rule_id": f"NET-00{i}", "opened": 10 - i, "days_open": 1.0, "muted_now": 0}
        for i in range(1, 10)
    ]
    _print_usage(rows)
    out = capsys.readouterr().out.splitlines()
    assert out[1] == "Checks that opened most in the last 30 days:"
    assert len(out) == 2 + 8 and out[2].strip() == "NET-001: opened 9 times, 1 day open in all"
    _print_usage([])
    assert capsys.readouterr().out == ""


def test_the_app_findings_route_has_usage(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from bidoctor.app import routes
    from bidoctor.core.paths import Paths

    paths = Paths(tmp_path)
    paths.data.mkdir(parents=True)
    with Store(paths.data / "monitor.db", free_bytes=lambda: 10 << 30) as s:
        s.update_findings([item("NET-003@camera:a", "NET-003")], NOW - DAY)
    monkeypatch.setattr(routes, "_recent_scans", lambda app: [])
    status, body = routes.findings(SimpleNamespace(paths=paths), {})
    assert status == 200 and body["source"] == "monitor"
    assert body["usage"][0]["rule_id"] == "NET-003"
