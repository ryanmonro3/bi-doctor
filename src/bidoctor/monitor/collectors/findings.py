"""The monitor's checks: every 15 minutes, the scan's rules on the monitor's own data.

The context is built as a scan builds it (Blue Iris settings and logs, Windows
history and settings), with two differences: the network results come from the
last 15 minutes of pings in the store instead of a 60-second test, and the live
camera state comes from the api collector's latest poll instead of a new login.
The results go to the writer, which tracks them in the ``findings`` table.
"""

from __future__ import annotations

import math
import time
from pathlib import Path
from typing import Any

from bidoctor.core.paths import Paths
from bidoctor.core.probe import ProbeResult
from bidoctor.monitor.collectors.network import Device
from bidoctor.monitor.runtime import Collector, FindingsUpdate, Record
from bidoctor.monitor.store import Store
from bidoctor.rules.coverage import held_keys, unevaluated

INTERVAL = 900.0
FIRST_DELAY = 300.0  # five minutes of fresh pings before the first evaluation
WINDOW = 900  # seconds of pings that make up the network results
API_MAX_AGE = 120.0  # an older api poll is not used (the api is failing)
LISTING_EVERY = 6 * 3600.0  # the recording folders' listing (STO-006, DB-003) is reused
SYSINFO_EVERY = 3600.0  # so is the Windows settings read (about 15 seconds of PowerShell)


def probes_from_store(
    store: Store, devices: list[Device], names: dict[str, str], since: int, until: int
) -> list[ProbeResult]:
    """The scan's network results, rebuilt from per-minute ping and port samples.

    Loss is exact (each ping is stored as 0 or 100). Round-trip times are stored as
    per-minute summaries, so each minute contributes its mean for most pings, and its
    95th percentile and maximum for the slowest 5% or so: percentiles over the window are
    close to, not exactly, those of the raw pings.
    """
    out: list[ProbeResult] = []
    for d in devices:
        loss = store.samples("loss_pct", d.subject_key, since, until, source="ping")
        if not loss:
            continue
        sent = sum(s.n for s in loss)
        received = round(sum(s.n * (100.0 - (s.value or 0.0)) / 100.0 for s in loss))
        rtts: list[float] = []
        for s in store.samples("rtt_ms", d.subject_key, since, until, source="ping"):
            if s.value is None or s.n <= 0:
                continue
            # Just over 5% at the minute's p95 or above, so a nearest-rank p95 lands there.
            slow = min(s.n, math.ceil(s.n * 0.05) + 1)
            p95 = s.p95 if s.p95 is not None else s.value
            top = s.max if s.max is not None else p95
            rtts += [s.value] * (s.n - slow) + [p95] * (slow - 1) + [top]
        ports = store.samples("port_ok_pct", d.subject_key, since, until, source="port")
        checks = sum(p.n for p in ports)
        ok = round(sum(p.n * (p.value or 0.0) / 100.0 for p in ports))
        out.append(
            ProbeResult(
                names.get(d.subject_key, d.subject_key),
                d.address,
                d.port,
                sent=sent,
                received=received,
                rtts=rtts,
                port_ok=ok,
                port_checks=checks,
            )
        )
    return out


class FindingsCollector(Collector):
    name = "findings"
    interval = INTERVAL
    first_delay = FIRST_DELAY

    def __init__(
        self,
        paths: Paths,
        devices: list[Device],
        names: dict[str, str],
        api: Any = None,
        scan: Any = None,
    ) -> None:
        self.paths = paths
        self.devices = devices
        self.names = names  # subject key -> the scan's probe name (camera display name)
        self.api = api  # the ApiCollector, for its latest poll
        self._scan = scan  # tests pass a fake run_scan
        self.last: dict[str, Any] = {}
        self.recordings: Any = None  # the last listing of the recording folders
        self.sysinfo: dict[str, Any] | None = None  # the last Windows settings read
        self.sysinfo_at = 0.0
        self.cache: dict[str, Any] = {}  # kept between runs: the checks' per-minute reads

    @property
    def store_path(self) -> Path:
        from bidoctor.monitor.store import default_path

        return default_path(self.paths)

    def collect(self, now: float) -> list[Record]:
        from bidoctor.core.scan import ScanInputs, run_scan

        scan = self._scan or run_scan
        started = time.monotonic()
        api = None
        if self.api is not None and now - getattr(self.api, "snapshot_ts", 0.0) <= API_MAX_AGE:
            api = self.api.snapshot
        recs = self.recordings
        if recs is not None and not 0 <= now - recs.listed_at < LISTING_EVERY:
            recs = None  # the scan lists the folders again
        info = self.sysinfo if 0 <= now - self.sysinfo_at < SYSINFO_EVERY else None
        with Store(self.store_path, readonly=True) as st:
            probes = probes_from_store(st, self.devices, self.names, int(now) - WINDOW, int(now))
            result = scan(
                ScanInputs(
                    probes=probes,
                    api=api,
                    use_api=False,
                    store=st,
                    recordings=recs,
                    sysinfo=info,
                    cache=self.cache,
                ),
                paths=self.paths,
                write_report=False,
            )
            # What the checks could not look at, asked while the store is still open: a
            # closed store would make every check that reads it "not checked".
            held_rules, held = unevaluated(result.context), held_keys(result.context)
        if info is None and getattr(result.context, "sysinfo", None):
            self.sysinfo, self.sysinfo_at = result.context.sysinfo, now
        self.recordings = getattr(getattr(result, "context", None), "recordings", None) or recs
        self.last = {
            "ts": now,
            "seconds": round(time.monotonic() - started, 1),
            "findings": len(result.findings),
            "rule_errors": [f"{e.rule_id}: {e.error}" for e in result.errors][:10],
            "used_api": api is not None,
            "probes": len(probes),
        }
        self.last["not_evaluated"] = sorted(held_rules)
        return [FindingsUpdate(now, [f.to_dict() for f in result.findings], held_rules, held)]

    def state(self) -> dict[str, Any]:
        return {"last": self.last}
