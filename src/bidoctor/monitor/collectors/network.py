"""Ping and port collectors: link quality to every camera, the router and the internet."""

from __future__ import annotations

import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass

from bidoctor.collector.icmp import Pinger, tcp_connect
from bidoctor.monitor.runtime import Collector, Reading, Record
from bidoctor.monitor.summary import Series


@dataclass(frozen=True)
class Device:
    subject_key: str  # "camera:pool", "device:router", "device:internet"
    address: str
    port: int | None = None
    fallback_port: int | None = None


class PingCollector(Collector):
    """Pings every device every ``every`` seconds on its own thread.

    Per ping: a loss reading (0 or 100, so the minute's mean is the loss in %) and,
    when answered, a round-trip reading. ``collect`` hands over what was gathered.
    """

    name = "ping"
    interval = 5.0

    def __init__(
        self,
        devices: list[Device],
        every: float = 1.0,
        *,
        pinger_factory: Callable[[], Pinger] = Pinger,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.devices = devices
        self.every = max(1.0, float(every))
        self.pinger_factory = pinger_factory
        self.clock = clock
        self._out: deque[Record] = deque(maxlen=100_000)
        self._stop = threading.Event()
        self._threads: list[threading.Thread] = []
        self.errors: dict[str, str] = {}

    def start(self) -> None:
        for d in self.devices:
            t = threading.Thread(
                target=self._loop, args=(d,), name=f"ping {d.subject_key}", daemon=True
            )
            self._threads.append(t)
            t.start()

    def ping_once(self, pinger: Pinger, d: Device) -> None:
        now = self.clock()
        try:
            res = pinger.ping(d.address, timeout_ms=min(1000, int(self.every * 1000)))
        except OSError as exc:  # name resolution failed and similar: counts as lost
            self.errors[d.subject_key] = str(exc)
            self._out.append(Reading(Series("ping", d.subject_key, "loss_pct", "%"), now, 100.0))
            return
        self._out.append(
            Reading(Series("ping", d.subject_key, "loss_pct", "%"), now, 0.0 if res.ok else 100.0)
        )
        if res.ok and res.rtt_ms is not None:
            self._out.append(
                Reading(Series("ping", d.subject_key, "rtt_ms", "ms"), now, res.rtt_ms)
            )

    def _loop(self, d: Device) -> None:
        try:
            pinger = self.pinger_factory()
        except OSError as exc:
            self.errors[d.subject_key] = str(exc)
            return
        try:
            while not self._stop.is_set():
                tick = time.monotonic()
                self.ping_once(pinger, d)
                self._stop.wait(max(0.0, self.every - (time.monotonic() - tick)))
        finally:
            pinger.close()

    def collect(self, now: float) -> list[Record]:
        out = []
        while self._out:
            out.append(self._out.popleft())
        return out

    def stop(self) -> None:
        self._stop.set()
        for t in self._threads:
            t.join(timeout=5)


class PortCollector(Collector):
    """Once a minute, opens each camera's stream port (falling back to its HTTP port)."""

    name = "port"
    interval = 60.0

    def __init__(
        self, devices: list[Device], *, connect: Callable[[str, int], float | None] = tcp_connect
    ) -> None:
        self.devices = [d for d in devices if d.port]
        self.connect = connect
        self.ports = {d.subject_key: d.port for d in self.devices}

    def collect(self, now: float) -> list[Record]:
        out: list[Record] = []
        for d in self.devices:
            port = self.ports[d.subject_key]
            ok = self.connect(d.address, port) is not None
            other = d.fallback_port if d.fallback_port and port != d.fallback_port else None
            if not ok and other and self.connect(d.address, other) is not None:
                self.ports[d.subject_key] = other  # the camera answers on its other port
                ok = True
            out.append(
                Reading(
                    Series("port", d.subject_key, "port_ok_pct", "%"), now, 100.0 if ok else 0.0
                )
            )
        return out
