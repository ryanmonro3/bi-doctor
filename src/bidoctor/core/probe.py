"""Short network test used by ``bidoctor scan``: ping and port check per device."""

from __future__ import annotations

import statistics
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field

from bidoctor.collector.icmp import Pinger, tcp_connect


@dataclass
class ProbeResult:
    name: str
    address: str
    port: int | None
    sent: int = 0
    received: int = 0
    rtts: list[float] = field(default_factory=list)
    port_ok: int = 0
    port_checks: int = 0
    error: str | None = None

    @property
    def loss_pct(self) -> float:
        return 100.0 * (self.sent - self.received) / self.sent if self.sent else 100.0

    def percentile(self, p: float) -> float | None:
        if not self.rtts:
            return None
        ordered = sorted(self.rtts)
        k = min(len(ordered) - 1, max(0, round(p / 100 * (len(ordered) - 1))))
        return ordered[k]

    @property
    def median_ms(self) -> float | None:
        return statistics.median(self.rtts) if self.rtts else None

    @property
    def reachable(self) -> bool:
        return self.received > 0 or self.port_ok > 0

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "address": self.address,
            "port": self.port,
            "sent": self.sent,
            "received": self.received,
            "loss_pct": round(self.loss_pct, 1),
            "median_ms": self.median_ms,
            "p95_ms": self.percentile(95),
            "max_ms": max(self.rtts) if self.rtts else None,
            "port_ok": self.port_ok,
            "port_checks": self.port_checks,
            "error": self.error,
        }


@dataclass(frozen=True)
class Target:
    name: str
    address: str
    port: int | None = None
    fallback_port: int | None = None  # tried when ``port`` refuses (e.g. HTTP-only cameras)


def _probe_one(
    t: Target,
    seconds: int,
    port_every: int,
    stop: threading.Event,
    pinger_factory: Callable[[], Pinger],
    connect: Callable[[str, int], float | None],
) -> ProbeResult:
    r = ProbeResult(t.name, t.address, t.port)
    try:
        pinger = pinger_factory()
    except OSError as exc:
        r.error = str(exc)
        return r
    try:
        for i in range(seconds):
            if stop.is_set():
                break
            tick = time.monotonic()
            try:
                res = pinger.ping(t.address, timeout_ms=1000)
            except OSError as exc:  # e.g. name resolution failed
                r.error = str(exc)
                break
            r.sent += 1
            if res.ok and res.rtt_ms is not None:
                r.received += 1
                r.rtts.append(res.rtt_ms)
            if r.port and i % port_every == 0:
                r.port_checks += 1
                if connect(t.address, r.port) is not None:
                    r.port_ok += 1
                elif (
                    t.fallback_port
                    and r.port != t.fallback_port
                    and not r.port_ok
                    and connect(t.address, t.fallback_port) is not None
                ):
                    r.port = t.fallback_port  # the camera answers on its other port
                    r.port_ok += 1
            stop.wait(max(0.0, 1.0 - (time.monotonic() - tick)))
    finally:
        pinger.close()
    return r


def probe(
    targets: list[Target],
    seconds: int = 60,
    port_every: int = 20,
    *,
    pinger_factory: Callable[[], Pinger] = Pinger,
    connect: Callable[[str, int], float | None] = tcp_connect,
    progress: Callable[[int], None] | None = None,
) -> list[ProbeResult]:
    """Ping every target once a second for ``seconds``, in parallel."""
    results: dict[int, ProbeResult] = {}
    stop = threading.Event()

    def worker(i: int, t: Target) -> None:
        results[i] = _probe_one(t, seconds, port_every, stop, pinger_factory, connect)

    threads = [
        threading.Thread(target=worker, args=(i, t), daemon=True) for i, t in enumerate(targets)
    ]
    for th in threads:
        th.start()
    try:
        for s in range(seconds):
            if progress:
                progress(s)
            if not any(th.is_alive() for th in threads):
                break
            time.sleep(1)
        for th in threads:
            th.join(timeout=5)
    except KeyboardInterrupt:
        stop.set()
        raise
    return [
        results.get(i, ProbeResult(t.name, t.address, t.port, error="no result"))
        for i, t in enumerate(targets)
    ]
