"""NET-003 judged on the monitor's last week of pings (0.5), the scan's test as fallback."""

import pytest

from bidoctor.core.probe import ProbeResult
from bidoctor.monitor.store import DAY, Store
from bidoctor.monitor.summary import Sample, Series
from bidoctor.rules.engine import Context, run_rules

T0 = 1_796_000_000 // DAY * DAY
HOUR = 3600


def bi():
    from bidoctor.discovery import model

    cams = {"gate": {"values": {"shortname": "gate", "enabled": 1}, "keys": {}}}
    return model.from_tree({"values": {}, "keys": {"Cameras": {"values": {}, "keys": cams}}})


@pytest.fixture
def store(tmp_path):
    with Store(tmp_path / "monitor.db", free_bytes=lambda: 10 << 30) as st:
        yield st


def fill(st, loss_for_hour, days=7, key="camera:gate"):
    """One sample a minute; ``loss_for_hour(h)``: loss % in hour h (0 = oldest)."""
    rows = []
    for h in range(days * 24):
        loss = loss_for_hour(h)
        for m in range(0, 60, 10):
            ts = T0 + h * HOUR + m * 60
            rows.append(Sample(Series("ping", key, "loss_pct", "%"), ts, 60, loss, 0, 100, None))
            rows.append(Sample(Series("ping", key, "rtt_ms", "ms"), ts, 60, 5.0, 1, 20, 9.0))
    st.write(rows, [])
    st.rollup(T0 + days * DAY + HOUR)


def net003(store, probes=()):
    found, errors = run_rules(Context(bi=bi(), store=store, probes=list(probes)), only=["NET-003"])
    assert not errors
    return found


def test_poor_for_hours_every_day_is_reported_with_its_trend(store):
    # 2 poor hours a day, then 5 a day in the last 3 days.
    fill(
        store, lambda h: 30.0 if h % 24 in (9, 10) or (h >= 96 and h % 24 in (11, 12, 13)) else 0.0
    )
    (f,) = net003(store)
    assert f.key == "NET-003@camera:gate" and f.severity.label == "high"  # 30% in the worst hour
    assert "poor for 23 of the last" in f.summary
    assert any(e.startswith("Getting worse") for e in f.evidence)
    assert any("monitor's pings" in e for e in f.evidence)


def test_one_bad_hour_in_a_week_is_not_a_finding_even_if_the_scan_minute_was_bad(store):
    fill(store, lambda h: 50.0 if h == 30 else 0.0)
    bad_minute = ProbeResult("gate", "192.0.2.10", 554, sent=60, received=40, rtts=[5.0] * 40)
    assert net003(store, [bad_minute]) == []  # the week decides, not the scan's minute


def test_without_history_the_scans_test_decides(store):
    bad_minute = ProbeResult("gate", "192.0.2.10", 554, sent=60, received=40, rtts=[5.0] * 40)
    (f,) = net003(store, [bad_minute])
    assert any("scan's network test" in e for e in f.evidence)
