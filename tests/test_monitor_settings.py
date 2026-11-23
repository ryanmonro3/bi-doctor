"""Settings and Windows-facts snapshots."""

import json
from pathlib import Path

from bidoctor.discovery.registry import load_tree
from bidoctor.monitor.collectors.settings import (
    SettingsCollector,
    SysinfoCollector,
    settings_snapshot,
    sysinfo_snapshot,
)

FIX = Path(__file__).parent / "fixtures" / "bi6"


def test_settings_snapshot_keeps_settings_and_drops_noise():
    tree = load_tree(FIX / "registry.json")
    snap = settings_snapshot(tree)
    gate = snap["cameras"]["cam5"]
    assert gate["watchdog"]["all"]["timeout"] == 10
    assert gate["watchdog"]["1"]["timeout"] == 30  # per profile, as Blue Iris uses it
    assert "clips" in gate and "values" in gate
    text = json.dumps(snap)
    assert "deepstack" not in text  # the old remote AI is never kept
    assert "dboffset" not in text and "lastalert" not in text  # counters Blue Iris updates
    assert snap == settings_snapshot(tree)  # same settings, same snapshot


def test_sysinfo_snapshot_drops_what_changes_by_itself():
    info = json.loads((FIX / "sysinfo.json").read_text("utf-8"))
    info["system_events"] = [{"kind": "disk_error"}]
    snap = sysinfo_snapshot(info)
    assert "system_events" not in snap
    assert all("free_gb" not in v for v in snap["volumes"])
    assert "last_boot" not in snap["os"] and "commit_limit_gb" not in snap["os"]
    assert snap["os"]["ram_gb"] == info["os"]["ram_gb"]
    assert all("allocated_mb" not in f for f in snap["pagefile"]["files"])
    assert snap["pagefile"]["automatic"] is True


def test_remote_desktop_and_page_file_growth_are_not_changes():
    info = json.loads((FIX / "sysinfo.json").read_text("utf-8"))
    rdp = json.loads(json.dumps(info))
    rdp["gpus"] = [{"name": "Microsoft Remote Display Adapter", "driver": "10.0", "date": "2006"},
                   info["gpus"]]  # fmt: skip
    rdp["os"]["commit_limit_gb"] = 18.8
    rdp["os"]["last_boot"] = "2026-11-22T22:41:47Z"
    rdp["pagefile"]["files"][0]["allocated_mb"] = 3097
    assert sysinfo_snapshot(rdp) == sysinfo_snapshot(info)
    driver = json.loads(json.dumps(info))
    driver["gpus"]["driver"] = "32.0.101.0001"  # a real driver update still shows
    assert sysinfo_snapshot(driver) != sysinfo_snapshot(info)


def test_collectors_return_snapshots():
    (s,) = SettingsCollector(lambda: load_tree(FIX / "registry.json")).collect(1000)
    assert s.kind == "settings" and s.ts == 1000
    (w,) = SysinfoCollector(lambda: {"os": {"caption": "Windows 11"}}).collect(1000)
    assert w.kind == "sysinfo" and w.data == {"os": {"caption": "Windows 11"}}


def test_first_snapshot_after_an_upgrade_is_not_a_change(tmp_path):
    from bidoctor.monitor.runtime import Writer
    from bidoctor.monitor.store import Store

    info = json.loads((FIX / "sysinfo.json").read_text("utf-8"))
    with Store(tmp_path / "m.db", free_bytes=lambda: 10 << 30) as st:
        st.snapshot("sysinfo", info, 1000)  # as an older version stored it, with last_boot
        w = Writer(st, 30)
        w.add(SysinfoCollector(lambda: info).collect(2000))
        w.flush(2000, everything=True)
        assert [e.kind for e in st.events()] == []
