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


def test_collectors_return_snapshots():
    (s,) = SettingsCollector(lambda: load_tree(FIX / "registry.json")).collect(1000)
    assert s.kind == "settings" and s.ts == 1000
    (w,) = SysinfoCollector(lambda: {"os": {"caption": "Windows 11"}}).collect(1000)
    assert w.kind == "sysinfo" and w.data == {"os": {"caption": "Windows 11"}}
