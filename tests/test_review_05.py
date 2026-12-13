"""Fixes from the independent review of 0.5 (review-0.5.md): each test is one case the
review found untested or wrong."""

import json
from datetime import timedelta
from types import SimpleNamespace

from bidoctor.core import config
from bidoctor.core.config import Config
from bidoctor.monitor.store import Event
from bidoctor.monitor.summary import Sample, Series
from bidoctor.rules.engine import Context
from test_checks_05 import NOW, bi_running, cam_with_cut, ctx_at, deck_files, listing, store  # noqa: F401
from test_rules import T0, bi_with, camera, logs_with, run


def test_the_live_snapshot_keeps_the_folder_figures_db003_needs():
    import io

    from bidoctor.api.client import BlueIrisApi
    from bidoctor.api.snapshot import take_snapshot
    from test_api import CREDS, FakeServer

    folder = {"name": "New", "used": 921025, "age": 160, "path": "E:\\\\New"}
    status = {
        "cpu": 12,
        "uptime": "1:00",
        "folders": [folder],
        "disks": [{"disk": "E:", "free": 32606}],
    }

    class StatusServer(FakeServer):
        def __call__(self, req, timeout=None):
            if json.loads(req.data)["cmd"] == "status":
                return io.BytesIO(json.dumps({"result": "success", "data": status}).encode())
            return super().__call__(req, timeout)

    snap = take_snapshot(BlueIrisApi("http://127.0.0.1:81", CREDS, opener=StatusServer()))
    assert snap.status["folders"] == [{"name": "New", "used": 921025, "age": 160}]  # no path
    assert snap.status["disks"] == [{"disk": "E:", "free": 32606}]
    from bidoctor.rules.storage import bi_folder_used_mb

    assert bi_folder_used_mb(Context(api=snap)) == {"new": 921025.0}


def test_the_monitor_lists_the_recording_folders_every_6_hours(tmp_path):
    from bidoctor.core.paths import Paths
    from bidoctor.discovery.recordings import Recordings
    from bidoctor.monitor.collectors.findings import LISTING_EVERY, FindingsCollector
    from bidoctor.monitor.store import Store

    paths = Paths(tmp_path)
    paths.data.mkdir(parents=True)
    Store(paths.data / "monitor.db", free_bytes=lambda: 10 << 30).close()
    seen = []

    def scan(inputs, *, paths, write_report):
        seen.append(inputs.recordings)
        recs = inputs.recordings or Recordings([], now[0])  # "listed" by the scan
        return SimpleNamespace(context=Context(recordings=recs), findings=[], errors=[])

    now = [float(NOW)]
    c = FindingsCollector(paths, [], {}, None, scan=scan)
    c.collect(now[0])
    first = c.recordings
    now[0] += 900
    c.collect(now[0])
    assert seen[0] is None and seen[1] is first  # reused
    now[0] += LISTING_EVERY
    c.collect(now[0])
    assert seen[2] is None  # listed again


def _fw(rules, nets, adapters=None, profiles=None):
    info = {"network_profiles": nets}
    if rules is not None:
        info["firewall_rules"] = rules
    if adapters is not None:
        info["adapters"] = adapters
    if profiles is not None:
        info["firewall_profiles"] = profiles
    return Context(sysinfo=info)


def test_sec002_blocked_case_needs_readable_rules_a_firewall_and_a_real_network_card():
    private_only = [
        {"name": "Blue Iris", "action": "Allow", "profile": "Private", "local_port": "81"}
    ]
    public_eth = [{"category": "Public", "interface": "Ethernet"}]
    (blocked,) = run(_fw(private_only, public_eth), "SEC-002")
    assert "Network profile: Public (Ethernet)" in blocked.evidence
    assert run(_fw(None, public_eth), "SEC-002") == []  # the rules could not be read
    off = [{"name": "Public", "enabled": False}]
    assert run(_fw(private_only, public_eth, profiles=off), "SEC-002") == []  # firewall off
    vpn = [
        {"category": "Public", "interface": "VPN"},
        {"category": "Private", "interface": "Ethernet"},
    ]
    eth = [{"name": "Ethernet", "status": "Up"}]
    assert run(_fw(private_only, vpn, adapters=eth), "SEC-002") == []  # only the VPN is Public


def _answers(st, since, until):
    s = Series("api", "camera:x", "fps", "fps")
    st.write([Sample(s, t, 1, 15.0, 15, 15, None) for t in range(since, until, 60)], [])


def test_api005_an_outage_ends_when_blue_iris_answers_even_without_a_back_event(store):  # noqa: F811
    bi_running(store, NOW - 6 * 3600, NOW)
    store.write([], [
        Event(NOW - 5 * 3600, "api", "web_unreachable", "", {}),  # the monitor restarted: no back
        Event(NOW - 2 * 3600, "api", "web_unreachable", "", {}),
        Event(NOW - 2 * 3600 + 1200, "api", "web_back", "", {"down_s": 1200}),
    ])  # fmt: skip
    _answers(store, NOW - 4 * 3600, NOW - 2 * 3600 - 60)
    _answers(store, NOW - 2 * 3600 + 1200, NOW)
    (f,) = run(ctx_at(store), "API-005")
    assert "Longest: 60 minutes; in total 80" in f.evidence and "not answering now" not in f.summary


def test_api005_and_sto005_are_not_checked_without_the_monitors_blue_iris_data(store):  # noqa: F811
    from bidoctor.rules.coverage import unevaluated

    s = Series("ping", "camera:gate", "loss_pct", "%")
    store.write([Sample(s, NOW - 60, 60, 0.0, 0, 0, None)], [])
    missing = unevaluated(ctx_at(store))
    assert "API-005" in missing and "STO-005" in missing and "SYS-007" not in missing
    _answers(store, NOW - 600, NOW)
    missing = unevaluated(ctx_at(store))
    assert "API-005" not in missing and "STO-005" not in missing


def test_sto006_no_size_suggestion_without_a_time_limit_and_no_incomplete_folders():
    bi = bi_with(cam_with_cut("Deck", clips={"groupgb": 40}))
    (f,) = run(Context(bi=bi, recordings=listing(deck_files(12))), "STO-006")
    assert "GB, so" not in f.fix[0] and '("Combine or cut video each"), so' in f.fix[0]
    assert run(Context(bi=bi, recordings=listing(deck_files(12), complete=False)), "STO-006") == []


def test_clip_cut_values_can_come_from_different_places():
    bi = bi_with(cam_with_cut("A", clips={"breaktime": 3600}, profile={"groupgb": 60}))
    assert (bi.cameras[0].cut_gb, bi.cameras[0].cut_hours) == (6.0, 1.0)


def test_a_moved_net005_mute_covers_only_the_mild_wired_case():
    cfg = config.Config.from_dict({"rules": {"NET-005@camera:w": {"muted": True}}})
    assert cfg.rules["NET-001@camera:w"].to_dict()["moved_from"] == "NET-005"  # kept on save
    cfg.connections = {"w": "wired"}
    bi = bi_with(camera("w"))
    (mild,) = run(Context(bi=bi, logs=logs_with("w", 2), config=cfg), "NET-001")
    assert mild.muted
    (heavy,) = run(Context(bi=bi, logs=logs_with("w", 60), config=cfg), "NET-001")
    assert not heavy.muted and heavy.severity.label == "high"
    plain = Config(connections={"w": "wired"})
    plain.rules = config.Config.from_dict({"rules": {"NET-001@camera:w": {"muted": True}}}).rules
    (h,) = run(Context(bi=bi, logs=logs_with("w", 60), config=plain), "NET-001")
    assert h.muted  # a mute made for NET-001 itself covers everything


def test_net003_needs_three_poor_hours_on_the_first_day(tmp_path):
    from bidoctor.core.probe import ProbeResult
    from bidoctor.monitor.store import Store

    def gate_findings(poor_hours):
        st = Store(tmp_path / f"m{poor_hours}.db", free_bytes=lambda: 10 << 30)
        key = "camera:gate"
        loss, rtt = Series("ping", key, "loss_pct", "%"), Series("ping", key, "rtt_ms", "ms")
        hours = range(NOW - 24 * 3600, NOW, 3600)
        poor = NOW - poor_hours * 3600
        rows = [Sample(loss, h, 60, 30.0 if h >= poor else 0.0, 0, 0, None) for h in hours]
        rows += [Sample(rtt, h, 60, 3.0, 1, 5, 4.0) for h in hours]
        st.write(rows, [])
        st.rollup(now=NOW + 3600)
        probe = [ProbeResult("gate", "192.0.2.9", None, 60, 60, [3.0] * 60)]
        ctx = ctx_at(st, bi=bi_with(camera("gate")), probes=probe)
        out = [f for f in run(ctx, "NET-003") if f.subject == "gate"]
        st.close()
        return out

    assert gate_findings(1) == []  # one poor hour in the first day is not enough
    (f,) = gate_findings(3)
    assert "poor for 3 of the last 24" in f.summary


def test_sys006_a_missing_service_section_is_not_a_program():
    from bidoctor.discovery import model

    as_service = model.from_tree({"values": {}, "keys": {"Options": {"values": {"Service": 1},
                                                                    "keys": {}}}})  # fmt: skip
    assert run(Context(bi=as_service, sysinfo={}), "SYS-006") == []  # cannot tell
    from dataclasses import replace

    unknown = replace(as_service, runs_as_service=None)
    (f,) = run(Context(bi=unknown, sysinfo={"service": None}), "SYS-006")
    assert "No Windows service runs BlueIris.exe" in f.evidence
    svc = {"name": "BlueIris", "state": "Running", "start": "Auto", "restarts": None}
    assert run(Context(bi=as_service, sysinfo={"service": svc}), "SYS-006") == []  # unknown


def test_ai003_needs_a_gpu_lost_line():
    from test_checks_05 import CPU, log

    assert run(Context(logs=log(CPU)), "AI-003") == []  # a PC without a usable GPU


def test_same_moment_losses_around_a_blue_iris_start_do_not_count():
    from bidoctor.analysis import triage

    t = 1_800_000_000
    losses = {k: [t + i] for i, k in enumerate("abcd")}
    assert triage.same_moments(losses, 4) == 1
    assert triage.same_moments(losses, 4, starts=[t - 30]) == 0


def test_sec007_keeps_only_known_ban_reasons():
    logs = logs_with("a", messages=[
        ("Banning [fd00::20]: bad URL match 3", T0 + timedelta(days=5)),
        ("Banning [fd00::21]: user admin from https://example.test/x", T0 + timedelta(days=6)),
    ])  # fmt: skip
    (f,) = run(Context(logs=logs), "SEC-007")
    text = json.dumps(f.to_dict())
    assert "admin" not in text and "example.test" not in text
    assert "another reason: 1" in f.evidence and "bad URL match: 1" in f.evidence
