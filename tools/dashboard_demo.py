"""Make a dashboard page from synthetic data, for reviewing the page and for screenshots.

Usage: python tools/dashboard_demo.py [output folder]   (default: %TEMP%\\bi-doctor-demo)

Builds a throwaway monitor store with made-up cameras and 8 days of data that act out
patterns seen on a real system: Wi-Fi cameras that drop by day (one with spikes at
01:00 and 03:00), Blue Iris memory climbing in daytime steps until a restart, the AI
losing the GPU, a crash, an update, notes, settings changes, findings, and gaps in the
monitor's data. Nothing here comes from a real PC.
"""

from __future__ import annotations

import math
import os
import random
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from bidoctor.dashboard import data, page  # noqa: E402
from bidoctor.monitor.store import Event, Store  # noqa: E402
from bidoctor.monitor.summary import Sample, Series  # noqa: E402

MIN, HOUR, DAY = 60, 3600, 86400
CAMERAS = {  # key: (name, connection, daytime loss %, spikes at night)
    "camera:garden": ("Garden", "wifi", 12.0, True),
    "camera:patio": ("Patio", "wifi", 9.0, False),
    "camera:porch": ("Porch", "wifi", 3.0, False),
    "camera:drive": ("Drive", "wired", 0.0, False),
}
DEVICES = {"device:router": "Router", "device:internet": "Internet"}


def local_hour(ts: int) -> float:
    t = datetime.fromtimestamp(ts)
    return t.hour + t.minute / 60


def daytime(ts: int) -> bool:
    return 6 <= local_hour(ts) < 17


def build_store(path: Path, now: int, days: int = 8, seed: int = 7) -> None:
    rnd = random.Random(seed)  # noqa: S311 - made-up demo data, not security
    start = now - days * DAY
    stopped = (now - 3 * DAY + 2 * HOUR, now - 3 * DAY + 2 * HOUR + 40 * MIN)  # monitor off
    web_down = (now - 2 * DAY + 10 * HOUR, now - 2 * DAY + 11 * HOUR)  # Blue Iris web server
    gpu_lost = now - 4 * DAY + 21 * HOUR + 41 * MIN
    restart = now - DAY - 3 * HOUR  # an update and restart: memory resets, GPU back
    crash = now - 5 * DAY + 14 * HOUR + 53 * MIN
    boot = now - 6 * DAY + 3 * HOUR  # Windows restarted (a Windows update)

    s = {}

    def series(source, subject, metric, unit):
        return s.setdefault((source, subject, metric), Series(source, subject, metric, unit))

    rows: list[Sample] = []
    events: list[Event] = []
    private = 2800.0
    for ts in range(start, now, MIN):
        if stopped[0] <= ts < stopped[1]:
            continue
        hour = local_hour(ts)
        day = daytime(ts)
        if ts == restart // MIN * MIN or ts == crash // MIN * MIN:
            private = 2800.0
        elif day and rnd.random() < 0.004:
            private += rnd.uniform(150, 600)  # a step during the day
        for key, (_, conn, loss_day, spikes) in CAMERAS.items():
            loss = loss_day * (1 if day else 0.12) * rnd.uniform(0.6, 1.4)
            if spikes and int(hour) in (1, 3) and rnd.random() < 0.7:
                loss = rnd.uniform(4, 9)
            rtt = (4 if conn == "wired" else 30) + (loss * 9 if day else 0) + rnd.uniform(0, 4)
            rows.append(
                Sample(series("ping", key, "loss_pct", "%"), ts, 60, round(loss, 2), 0, 100, None)
            )
            rows.append(Sample(series("ping", key, "rtt_ms", "ms"), ts, 60, round(rtt, 1), 1,
                               rtt * 4, rtt * (2.5 if conn == "wifi" else 1.5)))  # fmt: skip
            if not web_down[0] <= ts < web_down[1]:
                dip = loss > 8 and rnd.random() < 0.08
                fps = 15.0 - (rnd.uniform(5, 15) if dip else rnd.uniform(0, 0.3))
                rows.append(Sample(series("api", key, "fps", "fps"), ts, 4, round(fps, 2),
                                   max(0, fps - 2), 15.2, None))  # fmt: skip
                bps = (180_000 if day else 110_000) * rnd.uniform(0.9, 1.1)
                rows.append(
                    Sample(series("api", key, "bps", "B/s"), ts, 4, round(bps), None, None, None)
                )
            if loss > 6 and rnd.random() < loss / 150:
                events.append(Event(ts + 20, "bilog", "stream_loss", key, {}))
                events.append(Event(ts + 31, "bilog", "reconnected", key, {}))
        for key in DEVICES:
            rtt = (1.3 if key.endswith("router") else 4.5) + rnd.uniform(0, 1)
            rows.append(Sample(series("ping", key, "loss_pct", "%"), ts, 60, 0.0, 0, 0, None))
            rows.append(
                Sample(
                    series("ping", key, "rtt_ms", "ms"), ts, 60, round(rtt, 1), 1, rtt * 3, rtt * 2
                )
            )
        p = "process:blueiris"
        cpu = 9 + 2 * math.sin(hour / 24 * 2 * math.pi) + rnd.uniform(-0.5, 0.5)
        gpu3d = 0.0 if gpu_lost <= ts < restart else (0.25 if rnd.random() < 0.3 else 0.0)
        for metric, unit, v in (
            ("cpu_pct", "%", cpu), ("private_mb", "MB", private),
            ("handles", "", 1740 + rnd.randint(-8, 8)),
            ("gpu_3d_pct", "%", gpu3d), ("gpu_decode_pct", "%", 0.0),
            ("gpu_mem_mb", "MB", 700 + (private - 2800) * 0.45),
        ):  # fmt: skip
            rows.append(
                Sample(series("perf", p, metric, unit), ts, 4, round(v, 2), None, None, None)
            )
        commit = 6.0 + private / 1024
        limit = 16.8 if commit < 15.5 else 18.8
        m = "system:memory"
        for metric, unit, v in (
            ("commit_gb", "GB", commit), ("commit_limit_gb", "GB", limit),
            ("commit_pct", "%", commit / limit * 100),
            ("ram_pct", "%", min(95, 40 + private / 300)),
        ):  # fmt: skip
            rows.append(
                Sample(series("perf", m, metric, unit), ts, 4, round(v, 2), None, None, None)
            )
        up_since = boot if ts >= boot else boot - 19 * DAY
        rows.append(
            Sample(
                series("perf", "system:pc", "uptime_h", "h"),
                ts,
                4,
                (ts - up_since) / HOUR,
                None,
                None,
                None,
            )
        )
        if ts % 300 == 0:  # Blue Iris's storage figures, every 5 minutes
            total, alloc = 1907729.0, 1800000.0  # a 2 TB drive, folders limited to 1.8 TB
            used = min(alloc, 1650000 + (ts - start) / DAY * 9000)
            for metric, v in (
                ("total_mb", total),
                ("free_mb", total - used - 40000),
                ("over_mb", (total - used - 40000) - (alloc - used)),
            ):
                rows.append(
                    Sample(series("api", "drive:e:", metric, "MB"), ts, 1, v, None, None, None)
                )
        if day and rnd.random() < 0.02:
            ms = 700 if not gpu_lost <= ts < restart else 1400
            for cam in ("camera:porch", "camera:drive"):
                rows.append(Sample(series("bilog", cam, "ai_ms", "ms"), ts, 1,
                                   ms * rnd.uniform(0.7, 1.4), None, None, None))  # fmt: skip
    for key, outages in (("camera:garden", 3), ("camera:patio", 2)):
        for _ in range(outages):
            down = start + rnd.randint(1, days - 1) * DAY + rnd.randint(7, 15) * HOUR
            events.append(Event(down, "api", "camera_down", key, {"error": "Failed to connect"}))
            events.append(Event(down + rnd.randint(90, 1500), "api", "camera_up", key, {}))
    # A burst of Blue Iris database errors on every camera, ending with a stuck lock.
    burst = now - 9 * HOUR + 17 * MIN
    for i in range(240):
        cam = list(CAMERAS)[i % len(CAMERAS)]
        events.append(Event(burst + i, "bilog", "db_issue", cam, {"kind": "add_failed"}))
    events.append(Event(burst + 241, "bilog", "db_issue", "", {"kind": "live_sem_stuck"}))
    events += [
        Event(crash, "winevents", "crash", "", {"signature": "BlueIris.exe+0x1a2b3c (c0000005)",
                                                "version": "6.1.4", "uptime_s": 86000}),
        Event(boot, "winevents", "boot", "", {}),
        Event(crash + 15, "bilog", "bi_restarted_after_crash", "", {"version": "6.1.4"}),
        Event(gpu_lost, "bilog", "ai_error", "", {"kind": "detection_failed"}),
        Event(restart - 13, "bilog", "bi_stopped", "", {}),
        Event(restart, "bilog", "bi_started", "", {"version": "6.1.5"}),
        Event(restart + 2, "bilog", "ai_error", "", {"kind": "detection_failed"}),
        Event(now - 6 * DAY + 9 * HOUR, "settings", "settings_changed", "",
              {"changes": [{"path": "cameras/garden/watchdog/timeout", "old": 10, "new": 30}]}),
    ]  # fmt: skip
    with Store(path, free_bytes=lambda: 10 << 30) as st:
        st.write(rows, sorted(events, key=lambda e: e.ts))
        st.add_note("Moved the Wi-Fi access point", now - 6 * DAY + 20 * HOUR)
        st.add_note("Blue Iris updated and restarted", restart)
        f1 = {
            "key": "NET-007@camera:garden",
            "rule_id": "NET-007",
            "subject": "Garden",
            "title": "Stream losses happen at certain times of day",
            "severity": "medium",
        }
        f2 = {
            "key": "STB-001",
            "rule_id": "STB-001",
            "subject": "",
            "title": "Blue Iris crashes",
            "severity": "high",
        }
        f3 = {"key": "API-001@camera:patio", "rule_id": "API-001", "subject": "Patio",
              "title": "Camera has no signal right now", "severity": "high"}  # fmt: skip

        def f(key, rule, subject, title, severity):
            return {"key": key, "rule_id": rule, "subject": subject, "title": title,
                    "severity": severity}  # fmt: skip

        always = [
            f1,
            f("SEC-001", "SEC-001", "", "Web server may be reachable from the internet "
              "without HTTPS", "high"),
            f("NET-003@camera:garden", "NET-003", "Garden", "High latency or packet loss to "
              "a device", "high"),
            f("NET-001@camera:patio", "NET-001", "Patio", "Camera loses its stream often",
              "medium"),
            f("API-002@camera:porch", "API-002", "Porch", "Camera sends fewer frames than "
              "usual", "low"),
        ]  # fmt: skip
        st.update_findings(always, start + DAY)
        st.update_findings(always + [f2], crash + 900)
        st.update_findings(always + [f3], crash + 2 * DAY)
        st.update_findings(always, crash + 3 * DAY + 3600)
        st.update_findings(always, now - 2 * HOUR)
        st.rollup(now)


def main() -> int:
    args = [a for a in sys.argv[1:] if a != "--utc"]
    out = Path(args[0]) if args else Path(tempfile.gettempdir()) / "bi-doctor-demo"
    out.mkdir(parents=True, exist_ok=True)
    db = out / "demo-monitor.db"
    for suffix in ("", "-wal", "-shm"):
        Path(str(db) + suffix).unlink(missing_ok=True)
    now = int(time.time()) // MIN * MIN
    t0 = time.perf_counter()
    build_store(db, now)
    t1 = time.perf_counter()
    names = {k: v[0] for k, v in CAMERAS.items()} | DEVICES
    conns = {k: v[1] for k, v in CAMERAS.items()}
    with Store(db, readonly=True) as st:
        doc = data.build(st, now, names=names, connections=conns)
    if "--utc" in sys.argv:  # screenshots for the README: no hint of this PC's time zone
        doc["timezone"] = {"name": "UTC", "offsets": [[now - 400 * 86400, 0]]}
    html = page.render(doc)
    t2 = time.perf_counter()
    target = out / "dashboard.html"
    target.write_text(html, "utf-8")
    print(f"store {t1 - t0:.1f} s, page {t2 - t1:.1f} s, {len(html) / 2**20:.1f} MB")
    print(target)
    return 0


if __name__ == "__main__":
    os.environ.setdefault("PYTHONUTF8", "1")
    raise SystemExit(main())
