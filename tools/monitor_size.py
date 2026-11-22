"""Measure the monitor store's size with made-up data shaped like a real system.

Usage: python tools/monitor_size.py [days] [cameras]

Fills a temporary store with the series in docs/design/0.2-monitor.md (D2) for the
given number of days (default 1) and cameras (default 8), then prints rows, bytes
per row and a 30-day estimate. Nothing outside the temporary folder is touched.
"""

from __future__ import annotations

import random
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from bidoctor.monitor.store import DAY, Event, Store  # noqa: E402
from bidoctor.monitor.summary import Series, summarize  # noqa: E402

T0 = 1_795_000_000 // DAY * DAY


def series_for(cameras: int) -> tuple[list[Series], list[Series]]:
    cams = [f"camera:cam{i}" for i in range(cameras)]
    devices = cams + ["device:router", "device:internet"]
    minute = [Series("ping", d, m) for d in devices for m in ("loss_pct", "rtt_ms")]
    minute += [Series("port", c, "port_ok") for c in cams]
    minute += [Series("api", c, m) for c in cams for m in ("fps", "bps", "bps2")]
    minute += [Series("api", "process:blueiris", m) for m in ("cpu_pct", "mem_mb")]
    minute += [
        Series("perf", "process:blueiris", m)
        for m in ("cpu_pct", "private_mb", "gpu_decode_pct", "gpu_3d_pct", "gpu_compute_pct")
    ]
    slow = [Series("api", "drive:e:", m) for m in ("free_mb", "over_mb")]
    slow += [
        Series("api", f"folder:{f}", m)
        for f in ("new", "stored", "alerts")
        for m in ("used_mb", "age_h")
    ]
    return minute, slow


def fill(store: Store, days: int, cameras: int) -> int:
    rnd = random.Random(1)  # noqa: S311 - made-up measurements, not security
    minute, slow = series_for(cameras)
    rows = 0
    for m in range(days * 1440):
        ts = T0 + 60 * m
        batch = [summarize(s, ts, [rnd.uniform(1, 200) for _ in range(60)]) for s in minute]
        if m % 5 == 0:
            batch += [summarize(s, ts, [rnd.uniform(1, 9e5)]) for s in slow]
        if m % 22 == 0:  # about 65 AI checks a day
            batch.append(
                summarize(Series("bilog", "camera:cam0", "ai_ms"), ts, [rnd.uniform(800, 4000)])
            )
        events = (
            [Event(ts, "bilog", "stream_loss", "camera:cam1", {"line": "Signal: main stream loss"})]
            if m % 4 == 0
            else []
        )
        rows += store.write(batch, events)
    store.rollup(now=T0 + days * DAY + 3600)
    return rows


def main() -> None:
    days = int(sys.argv[1]) if len(sys.argv) > 1 else 1
    cameras = int(sys.argv[2]) if len(sys.argv) > 2 else 8
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "monitor.db"
        started = time.perf_counter()
        with Store(path, free_bytes=lambda: 10 << 30) as store:
            rows = fill(store, days, cameras)
            took = time.perf_counter() - started
            store.checkpoint()  # fold the write-ahead log in, as the monitor does
            as_written = path.stat().st_size
            store.db.execute("VACUUM")
            store.checkpoint()
            compact = path.stat().st_size
            events = store.info()["rows"]["events"]
    print(f"{days} day(s), {cameras} cameras: {rows:,} per-minute rows, {events:,} events")
    for label, size in (("as written", as_written), ("after VACUUM", compact)):
        print(
            f"{label:>12}: {size / 1e6:6.1f} MB, {size / rows:4.0f} bytes per row, "
            f"30 days about {size / days * 30 / 1e6:.0f} MB"
        )
    print(f"writing took {took:.1f} s ({took / days / 1440 * 1000:.1f} ms per minute of data)")


if __name__ == "__main__":
    main()
