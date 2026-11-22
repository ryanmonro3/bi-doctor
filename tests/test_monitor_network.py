"""Ping and port collectors with fake pings and connections."""

import time

from bidoctor.collector.icmp import PingResult
from bidoctor.monitor.collectors.network import Device, PingCollector, PortCollector

GATE = Device("camera:gate", "192.0.2.10", 554, 80)
ROUTER = Device("device:router", "192.0.2.1")


class FakePinger:
    def __init__(self, replies):
        self.replies = list(replies)
        self.closed = False

    def ping(self, address, timeout_ms=1000):
        r = self.replies.pop(0) if self.replies else None
        if isinstance(r, Exception):
            raise r
        return PingResult(True, r, 0) if r is not None else PingResult(False, None, 11010)

    def close(self):
        self.closed = True


def test_ping_readings_for_answered_and_lost_pings():
    c = PingCollector([GATE], pinger_factory=lambda: None, clock=lambda: 1000.0)
    p = FakePinger([12.0, None, OSError("no such host")])
    for _ in range(3):
        c.ping_once(p, GATE)
    got = [(r.series.metric, r.value) for r in c.collect(1000)]
    assert got == [("loss_pct", 0.0), ("rtt_ms", 12.0), ("loss_pct", 100.0), ("loss_pct", 100.0)]
    assert c.collect(1001) == []  # handed over once
    assert "no such host" in c.errors["camera:gate"]


def test_ping_threads_run_and_stop():
    pingers = []

    def factory():
        pingers.append(FakePinger([5.0] * 100))
        return pingers[-1]

    c = PingCollector([GATE, ROUTER], every=1.0, pinger_factory=factory)
    c.start()
    time.sleep(1.5)
    c.stop()
    readings = c.collect(time.time())
    assert {r.series.subject_key for r in readings} == {"camera:gate", "device:router"}
    assert all(p.closed for p in pingers) and len(pingers) == 2


def test_port_check_falls_back_to_the_http_port():
    answers = {("192.0.2.10", 554): None, ("192.0.2.10", 80): 3.0}
    c = PortCollector([GATE, ROUTER], connect=lambda host, port: answers[(host, port)])
    (r,) = c.collect(1000)
    assert (r.series.subject_key, r.value) == ("camera:gate", 100.0)
    assert c.ports["camera:gate"] == 80  # remembered
    answers[("192.0.2.10", 80)] = None
    (r,) = c.collect(1060)
    assert r.value == 0.0
