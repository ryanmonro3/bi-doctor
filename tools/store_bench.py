"""Time the dashboard's store queries on a large made-up store, with and without an
index on (series_id, ts). Usage: python tools/store_bench.py [days] [cameras]

Builds a temporary store with one-minute samples (rolled up to hourly) for every
camera's ping, frame rate and bitrate plus the PC's counters, then times
``dashboard.data.build`` and one camera's 30-day query; then adds the index, times them
again and reports the size change. Nothing outside the temporary folder is touched.
"""

from __future__ import annotations

import random
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from bidoctor.dashboard import data  # noqa: E402
from bidoctor.monitor.store import DAY, Store  # noqa: E402
from bidoctor.monitor.summary import Sample, Series  # noqa: E402

MIN = 60


def fill(st: Store, now: int, days: int, cameras: int) -> int:
    rnd = random.Random(1)  # noqa: S311 - made-up data, not security
    series = []
    for i in range(cameras):
        key = f"camera:cam{i}"
        series += [Series("ping", key, "loss_pct", "%"), Series("ping", key, "rtt_ms", "ms"),
                   Series("api", key, "fps", "fps"), Series("api", key, "bps", "B/s")]  # fmt: skip
    series += [Series("perf", "system:memory", m, "%") for m in ("commit_pct", "ram_pct")]
    series += [Series("perf", "process:blueiris", m, "%") for m in ("cpu_pct", "gpu_3d_pct")]
    start = now - days * DAY
    rows = 0
    batch: list[Sample] = []
    for ts in range(start, now, MIN):
        for s in series:
            v = rnd.uniform(0, 20)
            batch.append(Sample(s, ts, 60, v, v * 0.5, v * 1.5, None))
        if len(batch) >= 50_000:
            st.write(batch, [])
            rows += len(batch)
            batch = []
    st.write(batch, [])
    rows += len(batch)
    st.rollup(now)
    return rows


def timed(fn, repeat: int = 3) -> float:
    best = float("inf")
    for _ in range(repeat):
        t0 = time.perf_counter()
        fn()
        best = min(best, time.perf_counter() - t0)
    return best


def measure(path: Path, now: int, label: str) -> None:
    with Store(path, readonly=True) as st:
        build = timed(lambda: data.build(st, now, days=30), 2)
        one = timed(lambda: st.samples("loss_pct", "camera:cam3", now - 30 * DAY, now))
    print(f"{label:>14}: dashboard {build:5.2f} s, one camera 30 days {one * 1000:7.1f} ms, "
          f"file {path.stat().st_size / 2**20:6.1f} MB")  # fmt: skip


def main() -> int:
    days = int(sys.argv[1]) if len(sys.argv) > 1 else 30
    cameras = int(sys.argv[2]) if len(sys.argv) > 2 else 16
    now = int(time.time()) // DAY * DAY
    with tempfile.TemporaryDirectory() as d:
        path = Path(d) / "monitor.db"
        with Store(path, free_bytes=lambda: 10 << 40) as st:
            print(f"{fill(st, now, days, cameras):,} rows ({days} days, {cameras} cameras)")
            st.checkpoint()
        measure(path, now, "no index")
        with Store(path, free_bytes=lambda: 10 << 40) as st:
            st.db.execute("CREATE INDEX bench_samples ON samples (series_id, ts)")
            st.db.execute("CREATE INDEX bench_hourly ON hourly (series_id, ts)")
            st.db.commit()
            st.checkpoint()
        measure(path, now, "with the index")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
