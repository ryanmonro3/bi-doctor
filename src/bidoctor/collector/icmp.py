"""ICMP echo (ping) through the Windows IP Helper API.

``IcmpSendEcho`` works without administrator rights or raw sockets, unlike
raw-socket ping libraries. Standard library only (ctypes).
"""

from __future__ import annotations

import ctypes
import ipaddress
import socket
import sys
import time
from dataclasses import dataclass

IP_SUCCESS = 0


class _IpOptionInformation(ctypes.Structure):
    _fields_ = [
        ("Ttl", ctypes.c_ubyte),
        ("Tos", ctypes.c_ubyte),
        ("Flags", ctypes.c_ubyte),
        ("OptionsSize", ctypes.c_ubyte),
        ("OptionsData", ctypes.c_void_p),
    ]


class _IcmpEchoReply(ctypes.Structure):
    _fields_ = [
        ("Address", ctypes.c_ulong),
        ("Status", ctypes.c_ulong),
        ("RoundTripTime", ctypes.c_ulong),
        ("DataSize", ctypes.c_ushort),
        ("Reserved", ctypes.c_ushort),
        ("Data", ctypes.c_void_p),
        ("Options", _IpOptionInformation),
    ]


@dataclass(frozen=True)
class PingResult:
    ok: bool
    rtt_ms: float | None  # None when there was no reply
    status: int


class Pinger:
    """Reusable ping handle. Not thread-safe; create one per thread."""

    def __init__(self) -> None:
        if sys.platform != "win32":
            raise OSError("Pinger requires Windows")
        self._lib = ctypes.WinDLL("iphlpapi.dll", use_last_error=True)
        self._lib.IcmpCreateFile.restype = ctypes.c_void_p
        self._lib.IcmpSendEcho.argtypes = [
            ctypes.c_void_p,
            ctypes.c_ulong,
            ctypes.c_void_p,
            ctypes.c_ushort,
            ctypes.c_void_p,
            ctypes.c_void_p,
            ctypes.c_ulong,
            ctypes.c_ulong,
        ]
        self._lib.IcmpSendEcho.restype = ctypes.c_ulong
        self._lib.IcmpCloseHandle.argtypes = [ctypes.c_void_p]
        self._handle = self._lib.IcmpCreateFile()
        if not self._handle or self._handle == ctypes.c_void_p(-1).value:
            raise ctypes.WinError(ctypes.get_last_error())
        self._payload = b"bi-doctor" + b"\x00" * 23  # 32 bytes, like Windows ping
        size = ctypes.sizeof(_IcmpEchoReply) + len(self._payload) + 8 + 64
        self._reply = ctypes.create_string_buffer(size)

    def ping(self, address: str, timeout_ms: int = 1000) -> PingResult:
        ip = ipaddress.IPv4Address(socket.gethostbyname(address))
        dest = int.from_bytes(ip.packed, "little")
        start = time.perf_counter()
        n = self._lib.IcmpSendEcho(
            self._handle,
            dest,
            self._payload,
            len(self._payload),
            None,
            self._reply,
            len(self._reply),
            timeout_ms,
        )
        elapsed = (time.perf_counter() - start) * 1000
        if n == 0:
            return PingResult(False, None, ctypes.get_last_error())
        reply = _IcmpEchoReply.from_buffer(self._reply)
        if reply.Status != IP_SUCCESS:
            return PingResult(False, None, reply.Status)
        # RoundTripTime has 1 ms resolution; use the measured time for sub-ms replies.
        rtt = float(reply.RoundTripTime) if reply.RoundTripTime else round(elapsed, 2)
        return PingResult(True, rtt, IP_SUCCESS)

    def close(self) -> None:
        if self._handle:
            self._lib.IcmpCloseHandle(self._handle)
            self._handle = None

    def __enter__(self) -> Pinger:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()


def tcp_connect(host: str, port: int, timeout: float = 3.0) -> float | None:
    """Milliseconds to open a TCP connection, or None if it failed."""
    start = time.perf_counter()
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return round((time.perf_counter() - start) * 1000, 1)
    except OSError:
        return None
