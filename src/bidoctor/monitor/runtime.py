"""The monitor's runtime: collectors on their own threads, one writer, a heartbeat.

* Each collector runs in its own thread on its own interval and returns records.
* Records go on a queue to the single writer thread, which owns the store
  (docs/design/0.2-monitor.md, D3). Readings are summarised per minute first.
* A collector that raises is backed off (1, 2, 5, 15 minutes); the others go on.
* The heartbeat file (``data\\monitor.heartbeat.json``) says what each collector did
  last and holds their saved positions, so the monitor resumes where it stopped.
* A lock file makes sure only one monitor runs.

Tests drive the same code without threads through ``Monitor.step(now)``.
"""

from __future__ import annotations

import json
import os
import queue
import threading
import time
import traceback
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from bidoctor import __version__
from bidoctor.build import build_info
from bidoctor.monitor.store import HOUR, Event, Store, StoreError
from bidoctor.monitor.summary import MinuteSummarizer, Sample, Series

HEARTBEAT = "monitor.heartbeat.json"
LOCK = "monitor.lock"
STOP = "monitor.stop"  # created by uninstall and upgrades to ask the monitor to stop
BACKOFF = (60, 120, 300, 900)  # seconds after the 1st, 2nd, 3rd, 4th+ failure in a row
FLUSH_EVERY = 10  # seconds between writes of events
SAMPLES_EVERY = 300  # seconds between writes of per-minute samples (disk writes: see 0.2 design)
HEARTBEAT_EVERY = 60  # seconds between status file writes
MAINTAIN_EVERY = HOUR  # roll-up, retention and checkpoint


@dataclass(frozen=True, slots=True)
class Reading:
    """One raw measurement; the writer summarises readings per minute."""

    series: Series
    ts: float
    value: float


@dataclass(frozen=True, slots=True)
class Snapshot:
    """The current state of something (settings); stored only when it changed."""

    kind: str
    data: Any
    ts: float
    # Applied to the previous snapshot before comparing, so values a newer version no
    # longer records do not show up as changes.
    normalize: Callable[[Any], Any] | None = None


@dataclass(frozen=True, slots=True)
class FindingsUpdate:
    """One evaluation of the checks: `Finding.to_dict()` for each finding."""

    ts: float
    findings: list[dict[str, Any]]
    held_rules: dict[str, str] = field(default_factory=dict)  # check ID -> why not evaluated
    held_keys: dict[str, str] = field(default_factory=dict)  # finding key -> why not observed


Record = Reading | Sample | Event | Snapshot | FindingsUpdate


class Collector:
    """One data source. Subclasses set ``name`` and ``interval`` and implement ``collect``.

    ``collect`` may keep state between calls; ``state``/``restore`` save it in the
    heartbeat so a restart continues where it stopped (for example the log offset).
    """

    name = "collector"
    interval = 60.0
    first_delay = 0.0  # seconds after the monitor starts before the first run

    def start(self) -> None:  # noqa: B027 - optional hook
        """Called once before the first ``collect`` (start background work here)."""

    def collect(self, now: float) -> list[Record]:
        raise NotImplementedError

    def stop(self) -> None:  # noqa: B027 - optional hook
        """Called once at shutdown."""

    def state(self) -> dict[str, Any]:
        return {}

    def restore(self, state: dict[str, Any]) -> None:  # noqa: B027 - optional hook
        pass


@dataclass
class CollectorStatus:
    runs: int = 0
    records: int = 0
    failures_in_a_row: int = 0
    last_run: float | None = None
    last_ok: float | None = None
    last_error: str | None = None
    next_run: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "runs": self.runs,
            "records": self.records,
            "failures_in_a_row": self.failures_in_a_row,
            "last_run": self.last_run,
            "last_ok": self.last_ok,
            "last_error": self.last_error,
            "next_run": self.next_run,
        }


def settings_diff(old: Any, new: Any, limit: int = 50) -> list[dict[str, Any]]:
    """What changed between two snapshots: [{"path": "a/b", "old": .., "new": ..}]."""
    out: list[dict[str, Any]] = []

    def walk(a: Any, b: Any, path: str) -> None:
        if len(out) >= limit:
            return
        if isinstance(a, dict) and isinstance(b, dict):
            for k in sorted(set(a) | set(b), key=str):
                walk(a.get(k), b.get(k), f"{path}/{k}" if path else str(k))
        elif a != b:
            out.append({"path": path, "old": a, "new": b})

    walk(old, new, "")
    return out


# Events after which Windows or Blue Iris may be about to go down: the per-minute samples
# waiting for their batch are written at once, so the minutes before it are kept.
URGENT_EVENTS = frozenset({
    "crash", "bi_stopped", "unexpected_shutdown", "planned_shutdown", "hardware_error",
    "display_reset", "low_memory", "disk_error",
})  # fmt: skip
CLOCK_JUMP = 30.0  # seconds the wall clock may move against the steady clock unnoticed


class Writer:
    """Owns the store. Only ever used from one thread."""

    def __init__(
        self, store: Store, retention_days: int, samples_every: float = SAMPLES_EVERY
    ) -> None:
        self.store = store
        self.samples_every = samples_every
        self.last_samples = 0.0
        self.retention_days = retention_days
        self.summarizer = MinuteSummarizer()
        self.pending_samples: list[Sample] = []
        self.pending_events: list[Event] = []
        self.last_maintain = 0.0
        self.written = 0
        self.urgent = False

    def add(self, records: list[Record]) -> None:
        for r in records:
            if isinstance(r, Reading):
                self.summarizer.add(r.series, r.ts, r.value)
            elif isinstance(r, Sample):
                self.pending_samples.append(r)
            elif isinstance(r, Event):
                self.pending_events.append(r)
                if r.kind in URGENT_EVENTS:
                    self.urgent = True
            elif isinstance(r, Snapshot):
                self._snapshot(r)
            elif isinstance(r, FindingsUpdate):
                self.store.update_findings(
                    r.findings, int(r.ts), held_rules=r.held_rules, held_keys=r.held_keys
                )

    def _snapshot(self, s: Snapshot) -> None:
        previous = self.store.latest_snapshot(s.kind)
        if self.store.snapshot(s.kind, s.data, int(s.ts)) and previous is not None:
            old = s.normalize(previous[1]) if s.normalize else previous[1]
            changes = settings_diff(old, json.loads(json.dumps(s.data, default=str)))
            if changes:
                self.pending_events.append(
                    Event(int(s.ts), "settings", f"{s.kind}_changed", "", {"changes": changes})
                )

    def flush(self, now: float, *, everything: bool = False, mono: float | None = None) -> int:
        """Write what is due. ``now``: wall-clock time (for the records); ``mono``: a steady
        clock for the batch and maintenance timing (default ``now``), so a clock change
        cannot hold back or hurry the writes."""
        mono = now if mono is None else mono
        self.pending_samples += self.summarizer.flush(now, everything=everything)
        samples: list[Sample] = []
        # The first finished minutes are written at once (status shows data soon after a
        # start); after that, one batch every samples_every seconds, or at once after an
        # event that may come before Windows or Blue Iris goes down.
        due = mono - self.last_samples >= self.samples_every or self.urgent
        if self.pending_samples and (everything or due):
            samples, self.pending_samples = self.pending_samples, []
            self.last_samples = mono
        self.urgent = False
        events, self.pending_events = self.pending_events, []
        n = self.store.write(samples, events) if samples or events else 0
        self.written += n
        if mono - self.last_maintain >= MAINTAIN_EVERY:
            self.store.rollup(int(now))
            self.store.prune(self.retention_days, int(now))
            self.store.checkpoint()
            self.last_maintain = mono
        return n


class Monitor:
    def __init__(
        self,
        data_dir: Path,
        collectors: list[Collector],
        *,
        retention_days: int = 30,
        clock: Callable[[], float] = time.time,
        mono: Callable[[], float] | None = None,
        store_factory: Callable[[Path], Store] | None = None,
        log: Callable[[str], None] | None = None,
        flush_every: float = FLUSH_EVERY,
        samples_every: float = SAMPLES_EVERY,
        heartbeat_every: float = HEARTBEAT_EVERY,
    ) -> None:
        self.flush_every = flush_every
        self.samples_every = samples_every
        self.heartbeat_every = heartbeat_every
        self.data_dir = Path(data_dir)
        self.collectors = collectors
        self.retention_days = retention_days
        self.clock = clock  # wall time: the times on readings, events and the status file
        # Steady time: when collectors run, writes and the status file. With a fake wall
        # clock (tests) and no steady one, the steady clock follows the wall clock.
        self.mono = mono or (time.monotonic if clock is time.time else clock)
        self.store_factory = store_factory or (lambda p: Store(p))
        self.started = clock()
        start = self.mono()
        self.status = {
            c.name: CollectorStatus(next_run=start + c.first_delay if c.first_delay else 0.0)
            for c in collectors
        }
        self._offset: float | None = None  # wall minus steady time, to notice clock changes
        self.queue: queue.Queue[tuple[str, list[Record]]] = queue.Queue(maxsize=10_000)
        self.stopping = threading.Event()
        self.lock = threading.Lock()
        self.notes: list[str] = []
        self._log = log or (lambda _m: None)
        self.writer: Writer | None = None
        self.stopped: float | None = None
        self._lock_file = None

    # --- shared by the threaded run and step() --------------------------------

    def _check_clock(self, now: float, mono: float) -> list[Record]:
        """A ``clock_jump`` event when the wall clock moved against the steady clock (Windows
        set the time, or someone did): the timeline shows it, and times either side of it
        may not line up."""
        offset = now - mono
        prev, self._offset = self._offset, offset
        if prev is None or abs(offset - prev) <= CLOCK_JUMP:
            return []
        seconds = round(offset - prev)
        self._log(f"the clock moved by {seconds} s")
        return [Event(int(now), "monitor", "clock_jump", "", {"seconds": seconds})]

    def _run_collector(self, c: Collector, now: float, mono: float | None = None) -> list[Record]:
        """Run one collector. ``now``: wall time for its records; ``mono``: steady time for
        when it runs next (default ``now``)."""
        mono = now if mono is None else mono
        st = self.status[c.name]
        st.runs += 1
        st.last_run = now
        try:
            records = c.collect(now) or []
        except Exception as exc:  # one broken collector must not stop the others
            st.failures_in_a_row += 1
            st.last_error = f"{type(exc).__name__}: {exc}"
            wait = BACKOFF[min(st.failures_in_a_row, len(BACKOFF)) - 1]
            st.next_run = mono + wait
            self._log(f"{c.name} failed ({st.last_error}); next try in {wait} s")
            self._log(traceback.format_exc(limit=5))
            return []
        st.failures_in_a_row = 0
        st.last_ok = now
        st.records += len(records)
        st.next_run = mono + c.interval
        return records

    def heartbeat(self, now: float) -> dict[str, Any]:
        info = None
        if self.writer is not None:
            try:
                info = self.writer.store.info()
            except Exception as exc:  # noqa: BLE001 - status must still be written
                info = {"error": str(exc)}
        warnings = list(self.notes) + (list(self.writer.store.warnings) if self.writer else [])
        return {
            "pid": os.getpid(),
            "account": _account(),
            "version": __version__,
            "build": build_info(),
            "started": self.started,
            "updated": now,
            "stopped": self.stopped,
            "collectors": {name: st.to_dict() for name, st in self.status.items()},
            "state": {c.name: c.state() for c in self.collectors},
            "store": info,
            "warnings": warnings,
        }

    def write_heartbeat(self, now: float) -> None:
        path = self.data_dir / HEARTBEAT
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.heartbeat(now), indent=1, default=str), encoding="utf-8")
        os.replace(tmp, path)

    def restore_state(self) -> None:
        saved = read_heartbeat(self.data_dir)
        states = (saved or {}).get("state") or {}
        for c in self.collectors:
            if isinstance(states.get(c.name), dict):
                try:
                    c.restore(states[c.name])
                except Exception as exc:  # noqa: BLE001 - a bad saved state starts fresh
                    self.notes.append(f"{c.name}: saved position ignored ({exc})")

    # --- synchronous mode (tests, and one-off runs) ---------------------------

    def open(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.restore_state()
        self.writer = Writer(
            self.store_factory(self.data_dir / "monitor.db"),
            self.retention_days,
            self.samples_every,
        )
        for c in self.collectors:
            c.start()

    def step(self, now: float, mono: float | None = None) -> None:
        """Run every collector that is due, then write. No threads. ``mono``: the steady
        clock (default ``now``; tests pass both to move the wall clock alone)."""
        if self.writer is None:
            raise RuntimeError("call open() first")
        mono = now if mono is None else mono
        self.writer.add(self._check_clock(now, mono))
        for c in self.collectors:
            if mono >= self.status[c.name].next_run:
                self.writer.add(self._run_collector(c, now, mono))
        self.writer.flush(now, mono=mono)
        self.write_heartbeat(now)

    def close(self, now: float | None = None) -> None:
        now = self.clock() if now is None else now
        for c in self.collectors:
            try:
                c.stop()
            except Exception as exc:  # noqa: BLE001
                self._log(f"{c.name} did not stop cleanly: {exc}")
        self.stopped = now
        if self.writer is not None:
            self.writer.flush(now, everything=True)
            self.write_heartbeat(now)
            self.writer.store.close()
            self.writer = None

    # --- threaded mode (the real monitor) -------------------------------------

    def _collector_loop(self, c: Collector) -> None:
        while not self.stopping.is_set():
            mono = self.mono()
            wait = self.status[c.name].next_run - mono
            if wait > 0:
                self.stopping.wait(min(wait, 5))
                continue
            records = self._run_collector(c, self.clock(), mono)
            if records:
                try:
                    self.queue.put((c.name, records), timeout=30)
                except queue.Full:
                    self.notes.append(f"{c.name}: writer too slow, {len(records)} records dropped")

    def run(self, seconds: float | None = None) -> None:
        """Run until ``stop()`` (or for ``seconds``). The store lives on this thread."""
        if not self.acquire_lock():
            raise MonitorAlreadyRunning(f"Another monitor is running ({self.data_dir / LOCK}).")
        stop_file = self.data_dir / STOP
        try:
            stop_file.unlink(missing_ok=True)  # a request left over from before this run
            self.open()
            self.write_heartbeat(self.clock())
            threads = [
                threading.Thread(target=self._collector_loop, args=(c,), name=c.name, daemon=True)
                for c in self.collectors
            ]
            for t in threads:
                t.start()
            end = None if seconds is None else self.mono() + seconds
            next_flush = self.mono() + self.flush_every
            next_beat = self.mono() + self.heartbeat_every
            while not self.stopping.is_set():
                if end is not None and self.mono() >= end:
                    break
                if stop_file.exists():
                    self._log("stop requested")
                    break
                try:
                    _, records = self.queue.get(timeout=1)
                    self.writer.add(records)
                except queue.Empty:
                    pass
                now, mono = self.clock(), self.mono()
                self.writer.add(self._check_clock(now, mono))
                if mono >= next_flush or self.writer.urgent:
                    self.writer.flush(now, mono=mono)
                    next_flush = mono + self.flush_every
                if mono >= next_beat:
                    # The heartbeat saves each collector's position (the log offset): write
                    # what was read up to now first, so a position never gets ahead of the
                    # stored events. (Per-minute samples still wait for their batch.)
                    while not self.queue.empty():
                        self.writer.add(self.queue.get_nowait()[1])
                    self.writer.flush(now, mono=mono)
                    self.write_heartbeat(now)
                    next_beat = mono + self.heartbeat_every
            self.stopping.set()
            for t in threads:
                t.join(timeout=10)
            while not self.queue.empty():
                self.writer.add(self.queue.get_nowait()[1])
        finally:
            self.close()
            stop_file.unlink(missing_ok=True)
            self.release_lock()

    def stop(self) -> None:
        self.stopping.set()

    # --- one copy only ----------------------------------------------------------

    def acquire_lock(self) -> bool:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        f = open(self.data_dir / LOCK, "a+b")  # noqa: SIM115 - held for the whole run
        try:
            import msvcrt

            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        except ImportError:  # not Windows: tests on other systems
            pass
        except OSError:
            f.close()
            return False
        self._lock_file = f
        return True

    def release_lock(self) -> None:
        if self._lock_file is None:
            return
        try:
            import msvcrt

            self._lock_file.seek(0)
            msvcrt.locking(self._lock_file.fileno(), msvcrt.LK_UNLCK, 1)
        except ImportError, OSError:
            pass
        self._lock_file.close()
        self._lock_file = None


class MonitorAlreadyRunning(StoreError):
    pass


def read_heartbeat(data_dir: Path) -> dict[str, Any] | None:
    try:
        data = json.loads((Path(data_dir) / HEARTBEAT).read_text(encoding="utf-8"))
    except OSError, ValueError:
        return None
    return data if isinstance(data, dict) else None


def is_alive(
    heartbeat: dict[str, Any] | None, now: float, slack: float = 3 * HEARTBEAT_EVERY
) -> bool:
    """The monitor wrote its heartbeat recently and did not say it stopped."""
    if not heartbeat or heartbeat.get("stopped"):
        return False
    return now - float(heartbeat.get("updated") or 0) <= slack


def _account() -> str:
    """The Windows account the monitor runs as ("SYSTEM" for the scheduled task)."""
    try:
        import ctypes

        buf = ctypes.create_unicode_buffer(257)
        size = ctypes.c_uint32(257)
        if ctypes.windll.advapi32.GetUserNameW(buf, ctypes.byref(size)):
            return buf.value
    except AttributeError, OSError:
        pass
    return os.environ.get("USERNAME", "")


def lock_held(data_dir: Path) -> bool:
    """Another process holds the monitor lock (it is running)."""
    path = Path(data_dir) / LOCK
    if not path.exists():
        return False
    try:
        import msvcrt
    except ImportError:  # not Windows: no locking, so nothing can be running
        return False
    try:
        f = open(path, "r+b")  # noqa: SIM115 - closed below
    except OSError:
        return True
    try:
        f.seek(0)
        msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
    except OSError:
        return True
    else:
        f.seek(0)
        msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
        return False
    finally:
        f.close()


def request_stop(
    data_dir: Path, timeout: float = 30.0, sleep: Callable[[float], None] = time.sleep
) -> bool:
    """Ask a running monitor to stop and wait for it. True if none is running now."""
    data_dir = Path(data_dir)
    if not lock_held(data_dir):
        return True
    (data_dir / STOP).write_text("stop\n", encoding="ascii")
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not lock_held(data_dir):
            return True
        sleep(0.5)
    return False
