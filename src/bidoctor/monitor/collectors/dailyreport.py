"""Writes yesterday's daily report once it is past 00:05 local time."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any

from bidoctor.core.paths import Paths
from bidoctor.monitor import daily
from bidoctor.monitor.runtime import Collector, Record
from bidoctor.monitor.store import Event, Store, default_path

AFTER_MIDNIGHT = timedelta(minutes=5)
WAIT_FOR_SAMPLES = 3600  # after this, write the report even if the monitor stopped at midnight


class DailyReportCollector(Collector):
    name = "dailyreport"
    interval = 300.0
    first_delay = 120.0

    def __init__(
        self,
        paths: Paths,
        names: dict[str, str],
        folder_limits: dict[str, dict[str, float | None]],
        local_now: Callable[[float], datetime] = datetime.fromtimestamp,
    ) -> None:
        self.paths = paths
        self.names = names
        self.folder_limits = folder_limits
        self.local_now = local_now
        self.last_date: str | None = None  # the newest day with a report

    def collect(self, now: float) -> list[Record]:
        local = self.local_now(now)
        day = (local - AFTER_MIDNIGHT).date() - timedelta(days=1)
        if self.last_date is not None and day.isoformat() <= self.last_date:
            return []
        with Store(default_path(self.paths), readonly=True) as st:
            if not daily.has_data(st, day):
                self.last_date = day.isoformat()  # nothing recorded that day
                return []
            _, end = daily.day_bounds(day)
            latest = st.latest_sample_ts() or 0
            if latest < end - 120 and now < end + WAIT_FOR_SAMPLES:
                return []  # the day's last minutes are not written yet (they come in batches)
            data = daily.build_daily(st, day, self.names, self.folder_limits)
        page = daily.write_daily(data, self.paths.reports)
        self.last_date = day.isoformat()
        daily.prune(self.paths.reports, local.date())
        info = {"date": data["date"], "folder": page.parent.name}
        return [Event(int(now), "dailyreport", "daily_report", "", info)]

    def state(self) -> dict[str, Any]:
        return {"last_date": self.last_date}

    def restore(self, state: dict[str, Any]) -> None:
        if isinstance(state.get("last_date"), str):
            self.last_date = state["last_date"]
