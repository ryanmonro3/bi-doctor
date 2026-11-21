"""Scan network test with a fake pinger and port check (no network needed)."""

from bidoctor.collector.icmp import PingResult
from bidoctor.core.probe import Target, probe


class FakePinger:
    def ping(self, address, timeout_ms=1000):
        return PingResult(True, 3.0, 0)

    def close(self):
        pass


def test_port_check_falls_back_to_http_port():
    open_ports = {("192.0.2.4", 80)}

    def connect(addr, port):
        return 1.0 if (addr, port) in open_ports else None

    targets = [
        Target("http-only", "192.0.2.4", 554, 80),
        Target("rtsp", "192.0.2.5", 554, 80),
    ]
    a, b = probe(targets, seconds=3, port_every=1, pinger_factory=FakePinger, connect=connect)
    assert a.port == 80
    assert a.port_ok == 3
    assert b.port == 554
    assert b.port_ok == 0
