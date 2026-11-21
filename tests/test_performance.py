"""Performance budget: a scan of a busy system must stay quick and small.

The busy case is 16 cameras with 30 days of logs, about 145,000 lines. That is
more than the real system the fixtures come from (8 cameras, which logs roughly
3,000-5,000 lines a day). The budget is generous enough for slow CI machines,
but catches anything that is accidentally quadratic or keeps far too much in
memory.
"""

import time
import tracemalloc
from datetime import datetime, timedelta
from pathlib import Path

from bidoctor.core.paths import Paths
from bidoctor.core.scan import ScanInputs, run_scan
from bidoctor.discovery import registry

FIX = Path(__file__).parent / "fixtures" / "bi6"
CAMERAS = 16
DAYS = 30
LINES_PER_CAMERA_DAY = 300
SECONDS_BUDGET = 120  # the user-facing target; measured ~28 s even under coverage + tracemalloc
MEMORY_BUDGET_MB = 300

MESSAGES = [
    "Signal: main stream loss",
    "Signal: network retry",
    "Signal: restored",
    "MOTION",
    "Triggered",
    "Signal: socket error 10054",
]


def _write_logs(folder: Path) -> int:
    start = datetime(2026, 10, 20)
    lines_by_file: dict[str, list[str]] = {}
    step = timedelta(seconds=86400 // LINES_PER_CAMERA_DAY)
    n = 0
    for day in range(DAYS):
        for cam in range(CAMERAS):
            t = start + timedelta(days=day, seconds=cam)
            for i in range(LINES_PER_CAMERA_DAY):
                stamp = t.strftime("%m/%d/%Y %I:%M:%S.") + f"{i % 1000:03d} " + t.strftime("%p")
                name = f"{t:%Y%m}.txt"
                msg = MESSAGES[(i + cam) % len(MESSAGES)]
                lines_by_file.setdefault(name, []).append(f"1\t{stamp}\tcam{cam + 1}\t{msg}")
                t += step
                n += 1
    for name, lines in lines_by_file.items():
        (folder / name).write_text("\n".join(lines), encoding="utf-8")
    return n


def test_busy_system_scan_budget(tmp_path):
    logs = tmp_path / "log"
    logs.mkdir()
    lines = _write_logs(logs)
    assert lines == CAMERAS * DAYS * LINES_PER_CAMERA_DAY

    inputs = ScanInputs(
        tree=registry.load_tree(FIX / "registry.json"),
        log_files=sorted(logs.glob("*.txt")),
        events_xml=FIX / "events.xml",
        sysinfo_json=FIX / "sysinfo.json",
        ping_seconds=0,
    )
    tracemalloc.start()
    t0 = time.perf_counter()
    result = run_scan(inputs, paths=Paths(tmp_path / "home"), out_dir=tmp_path / "report")
    elapsed = time.perf_counter() - t0
    _, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    assert result.log_stats.parsed == lines
    assert result.log_stats.errors == 0
    assert not result.errors
    peak_mb = peak / 1_000_000
    print(f"\nbusy scan: {lines} lines in {elapsed:.1f} s, peak {peak_mb:.0f} MB")
    assert elapsed < SECONDS_BUDGET, f"scan took {elapsed:.1f} s"
    assert peak_mb < MEMORY_BUDGET_MB, f"scan used {peak_mb:.0f} MB"
