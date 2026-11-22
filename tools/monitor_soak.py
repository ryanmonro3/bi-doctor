"""Soak test: run the real monitor with fast fake collectors and check that memory,
threads and handles stay flat.

Usage: python tools/monitor_soak.py [seconds]      (default 180)

The fake collectors run every 50 ms, far more often than the real ones, so a few
minutes here exercise as many collect-and-write cycles as days of normal running.
Exits 1 if anything grows after the warm-up. Writes only to a temporary folder.
"""

from __future__ import annotations

import os
import random
import sys
import tempfile
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from bidoctor.monitor.runtime import Collector, Monitor, Reading, Snapshot  # noqa: E402
from bidoctor.monitor.store import Event, Store  # noqa: E402
from bidoctor.monitor.summary import Series  # noqa: E402

WARMUP = 30.0
MAX_MEMORY_GROWTH_MB = 25
MAX_HANDLE_GROWTH = 40


class FastFake(Collector):
    interval = 0.05

    def __init__(self, name: str, seed: int) -> None:
        self.name = name
        self.rnd = random.Random(seed)  # noqa: S311 - made-up data
        self.series = [
            Series(name, f"camera:cam{i}", m) for i in range(10) for m in ("a", "b", "c")
        ]
        self.calls = 0

    def collect(self, now: float) -> list:
        self.calls += 1
        out: list = [Reading(s, now, self.rnd.uniform(0, 100)) for s in self.series]
        if self.calls % 7 == 0:
            out.append(Event(int(now), self.name, "stream_loss", "camera:cam1", {"line": "x" * 60}))
        if self.calls % 50 == 0:
            out.append(Snapshot(f"{self.name}_settings", {"value": self.calls // 500}, now))
        if self.calls % 97 == 0:
            raise OSError("simulated failure")  # exercises the back-off path
        return out


class Broken(Collector):
    name = "broken"
    interval = 0.05

    def collect(self, now: float) -> list:
        raise RuntimeError("always fails")


def process_stats() -> tuple[float, int]:
    """(private memory in MB, handle count) of this process."""
    from bidoctor.monitor.winperf import WindowsPerf

    w = WindowsPerf()
    try:
        _, private, handles = w.process(os.getpid())
    finally:
        w.close()
    return private / 2**20, handles


def main() -> int:
    seconds = float(sys.argv[1]) if len(sys.argv) > 1 else 180.0
    with tempfile.TemporaryDirectory() as tmp:
        collectors = [FastFake(f"fake{i}", i) for i in range(4)] + [Broken()]
        m = Monitor(
            Path(tmp),
            collectors,
            store_factory=lambda p: Store(p, free_bytes=lambda: 10 << 30),
            flush_every=1.0,
        )
        # The back-off would park failing collectors for minutes; keep them busy instead.
        import bidoctor.monitor.runtime as rt

        rt.BACKOFF = (0.05, 0.05, 0.05, 0.05)
        runner = threading.Thread(target=m.run, kwargs={"seconds": seconds}, daemon=True)
        started = time.time()
        runner.start()
        samples = []
        while runner.is_alive():
            time.sleep(5)
            mem, handles = process_stats()
            samples.append((time.time() - started, mem, handles, threading.active_count()))
            t, threads = samples[-1][0], samples[-1][3]
            print(f"{t:6.0f} s  memory {mem:7.1f} MB  handles {handles:5d}  threads {threads}")
        runner.join()
        with Store(Path(tmp) / "monitor.db", readonly=True) as st:
            rows = st.info()["rows"]
    after = [s for s in samples if s[0] >= WARMUP]
    if len(after) < 2:
        print("Run longer than the warm-up to judge growth.")
        return 1
    first, last = after[0], after[-1]
    grew_mem = last[1] - first[1]
    grew_handles = last[2] - first[2]
    peak_threads = max(s[3] for s in after)
    print(
        f"\nrows {rows['samples']:,} minute samples, {rows['events']:,} events, "
        f"{sum(c.calls for c in collectors[:4]):,} collector calls"
    )
    print(
        f"after warm-up: memory {grew_mem:+.1f} MB, handles {grew_handles:+d}, "
        f"peak threads {peak_threads}"
    )
    ok = (
        grew_mem <= MAX_MEMORY_GROWTH_MB
        and grew_handles <= MAX_HANDLE_GROWTH
        and peak_threads <= first[3]
    )
    print("OK: flat" if ok else "FAIL: something keeps growing")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
