"""Blue Iris process and GPU use, every 15 seconds.

Measures the Blue Iris *service* process, found through the Service Control Manager:
the console window is a second BlueIris.exe and is not counted. The built-in AI
runs inside the service process, so its GPU work shows up here
(docs/design/research-0.2.md).
"""

from __future__ import annotations

import os
from typing import Any

from bidoctor.monitor.runtime import Collector, Reading, Record
from bidoctor.monitor.summary import Series

SUBJECT = "process:blueiris"
SYSTEM = "system:memory"
PC = "system:pc"  # the PC itself: its uptime
ENGINES = {"VideoDecode": "gpu_decode_pct", "3D": "gpu_3d_pct", "Compute": "gpu_compute_pct"}


def engine_metric(instance: str) -> str | None:
    """'pid_8492_luid_..._engtype_Compute_1' -> 'gpu_compute_pct'."""
    _, _, kind = instance.rpartition("engtype_")
    for prefix, metric in ENGINES.items():
        if kind == prefix or kind.startswith(prefix + "_"):
            return metric
    return None


class PerfCollector(Collector):
    name = "perf"
    interval = 15.0

    def __init__(self, source: Any, service: str = "BlueIris", cpus: int | None = None) -> None:
        self.source = source
        self.service = service
        self.cpus = cpus or os.cpu_count() or 1
        self.pid: int | None = None
        self._last: tuple[float, float] | None = None  # (wall time, CPU seconds)

    def collect(self, now: float) -> list[Record]:
        # Also while Blue Iris is not running.
        out: list[Record] = self._system_memory(now) + self._uptime(now)
        pid = self.source.service_pid(self.service)
        if pid != self.pid:  # started, stopped or restarted: start the CPU sums again
            self.pid, self._last = pid, None
        if pid is None:
            return out

        def read(metric: str, unit: str, value: float) -> None:
            out.append(Reading(Series("perf", SUBJECT, metric, unit), now, value))

        proc = self.source.process(pid)
        if proc is not None:
            cpu_s, private, handles = proc
            if self._last is not None and now > self._last[0]:
                used = (cpu_s - self._last[1]) / (now - self._last[0])
                read("cpu_pct", "%", max(0.0, 100 * used / self.cpus))  # of the whole PC
            self._last = (now, cpu_s)
            if private >= 0:
                read("private_mb", "MB", private / 2**20)
            if handles >= 0:
                read("handles", "", float(handles))
        engines, memory = self.source.gpu()
        tag = f"pid_{pid}_"
        use: dict[str, float] = {m: 0.0 for m in ENGINES.values()}
        seen = False
        for instance, value in engines.items():
            metric = engine_metric(instance)
            if metric and instance.startswith(tag):
                use[metric] += value
                seen = True
        if engines:  # counters work: no use by this process means 0%
            for metric, value in use.items():
                read(metric, "%", min(value, 100.0) if seen else 0.0)
        gpu_mem = sum(v for name, v in memory.items() if name.startswith(tag))
        if memory:
            read("gpu_mem_mb", "MB", gpu_mem / 2**20)
        return out

    def _uptime(self, now: float) -> list[Record]:
        read = getattr(self.source, "system_uptime", None)
        seconds = read() if read else None
        if seconds is None or seconds < 0:
            return []
        return [Reading(Series("perf", PC, "uptime_h", "h"), now, seconds / 3600)]

    def _system_memory(self, now: float) -> list[Record]:
        read = getattr(self.source, "system_memory", None)
        m = read() if read else None
        if not m:
            return []
        load, _ram_total, _ram_free, limit, commit_free = m
        used = max(0, limit - commit_free)
        out: list[Record] = [Reading(Series("perf", SYSTEM, "ram_pct", "%"), now, load)]
        if limit > 0:
            out += [
                Reading(Series("perf", SYSTEM, "commit_pct", "%"), now, 100 * used / limit),
                Reading(Series("perf", SYSTEM, "commit_gb", "GB"), now, used / 2**30),
                Reading(Series("perf", SYSTEM, "commit_limit_gb", "GB"), now, limit / 2**30),
            ]
        return out

    def stop(self) -> None:
        close = getattr(self.source, "close", None)
        if close:
            close()
