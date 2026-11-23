"""Writes a crash page once the 5 minutes after a Blue Iris crash are in the store."""

from __future__ import annotations

from typing import Any

from bidoctor.core.paths import Paths
from bidoctor.monitor import incidents
from bidoctor.monitor.runtime import SAMPLES_EVERY, Collector, Record
from bidoctor.monitor.store import DAY, Event, Store, default_path

# Seconds after the window ends before the page is written: samples reach the store in
# batches every SAMPLES_EVERY seconds, after the minute they summarise has ended.
SETTLE = 120 + int(SAMPLES_EVERY)


class CrashPagesCollector(Collector):
    name = "crashpages"
    interval = 60.0
    first_delay = 60.0

    def __init__(self, paths: Paths, names: dict[str, str]) -> None:
        self.paths = paths
        self.names = names
        self.done_until: int | None = None  # crashes up to this time have pages

    def collect(self, now: float) -> list[Record]:
        until = int(now) - incidents.AFTER - SETTLE
        since = self.done_until + 1 if self.done_until is not None else int(now) - DAY
        if until < since:
            return []
        out: list[Record] = []
        with Store(default_path(self.paths), readonly=True) as st:
            for crash in incidents.unplanned_crashes(st, since, until + 1):
                page = incidents.write_crash(
                    incidents.build_crash(st, crash, self.names), self.paths.reports
                )
                out.append(
                    Event(int(now), "crashpages", "crash_page", "",
                          {"crash_ts": crash.ts, "folder": page.parent.name})
                )  # fmt: skip
        self.done_until = until
        if out:
            incidents.prune(self.paths.reports, now)
        return out

    def state(self) -> dict[str, Any]:
        return {"done_until": self.done_until}

    def restore(self, state: dict[str, Any]) -> None:
        if isinstance(state.get("done_until"), int):
            self.done_until = state["done_until"]
