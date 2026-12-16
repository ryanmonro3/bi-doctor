"""The monitor's SQLite store (docs/design/0.2-monitor.md, D2).

* One file, ``data\\monitor.db``, in WAL mode. Times are UTC seconds.
* One writer: the monitor opens it writable from one thread. Everything else (checks,
  reports, the dashboard later) opens it read-only.
* ``series`` holds each measured thing once; ``samples`` (per minute) and ``hourly``
  refer to it by number, which keeps the busiest table small.
* A damaged file is moved aside (``monitor.db.bad-<time>``) and a new one started.
  A file written by a newer bi-doctor is never written to.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import sqlite3
import time
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from bidoctor import __version__
from bidoctor.monitor.summary import Sample, Series, percentile

SCHEMA_VERSION = 4
DB_NAME = "monitor.db"

HOUR = 3600
DAY = 86400
HOURLY_KEEP_DAYS = 365
EVENTS_KEEP_DAYS = 365
NOTES_KEEP_DAYS = 365
SNAPSHOTS_KEEP = 30  # full snapshots per kind
MIN_FREE_BYTES = 1 << 30  # below this, samples stop; events are still kept
ROLLUP_MARGIN = 120  # an hour is rolled up this many seconds after it ends

SCHEMA = """
CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE series (
    id INTEGER PRIMARY KEY,
    source TEXT NOT NULL, subject_key TEXT NOT NULL, metric TEXT NOT NULL,
    unit TEXT NOT NULL DEFAULT '',
    UNIQUE (source, subject_key, metric)
);
CREATE INDEX series_metric ON series (metric, subject_key);
CREATE TABLE samples (
    series_id INTEGER NOT NULL, ts INTEGER NOT NULL, n INTEGER NOT NULL,
    value REAL, min REAL, max REAL, p95 REAL,
    PRIMARY KEY (ts, series_id)
) WITHOUT ROWID;
CREATE TABLE hourly (
    series_id INTEGER NOT NULL, ts INTEGER NOT NULL, n INTEGER NOT NULL,
    value REAL, min REAL, max REAL, p95 REAL,
    PRIMARY KEY (ts, series_id)
) WITHOUT ROWID;
CREATE TABLE events (
    id INTEGER PRIMARY KEY, ts INTEGER NOT NULL, source TEXT NOT NULL,
    subject_key TEXT NOT NULL DEFAULT '', kind TEXT NOT NULL, data_json TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX events_ts ON events (ts);
CREATE INDEX events_kind_ts ON events (kind, ts);
CREATE TABLE snapshots (
    id INTEGER PRIMARY KEY, ts INTEGER NOT NULL, kind TEXT NOT NULL,
    hash TEXT NOT NULL, data_json TEXT NOT NULL
);
CREATE INDEX snapshots_kind_ts ON snapshots (kind, ts);
CREATE TABLE notes (id INTEGER PRIMARY KEY, ts INTEGER NOT NULL, text TEXT NOT NULL);
CREATE INDEX notes_ts ON notes (ts);
CREATE TABLE findings (
    key TEXT PRIMARY KEY, rule_id TEXT NOT NULL,
    first_seen INTEGER NOT NULL, last_seen INTEGER NOT NULL,
    severity TEXT NOT NULL, state TEXT NOT NULL, muted_until TEXT,
    subject TEXT NOT NULL DEFAULT '', title TEXT NOT NULL DEFAULT '',
    muted INTEGER NOT NULL DEFAULT 0, resolved_at INTEGER, times_opened INTEGER NOT NULL DEFAULT 1,
    held TEXT, last_held INTEGER
);
"""

# schema version -> SQL that upgrades a database from the version before it.
# 3: samples and hourly keyed by (ts, series_id), so each minute's rows are appended to
#    the same few pages instead of one page per series (about 20 times fewer bytes written).
MIGRATIONS: dict[int, str] = {
    2: """
ALTER TABLE findings ADD COLUMN subject TEXT NOT NULL DEFAULT '';
ALTER TABLE findings ADD COLUMN title TEXT NOT NULL DEFAULT '';
ALTER TABLE findings ADD COLUMN muted INTEGER NOT NULL DEFAULT 0;
ALTER TABLE findings ADD COLUMN resolved_at INTEGER;
ALTER TABLE findings ADD COLUMN times_opened INTEGER NOT NULL DEFAULT 1;
""",
    3: """
CREATE TABLE samples_v3 (
    series_id INTEGER NOT NULL, ts INTEGER NOT NULL, n INTEGER NOT NULL,
    value REAL, min REAL, max REAL, p95 REAL,
    PRIMARY KEY (ts, series_id)
) WITHOUT ROWID;
INSERT INTO samples_v3 SELECT series_id, ts, n, value, min, max, p95 FROM samples;
DROP TABLE samples;
ALTER TABLE samples_v3 RENAME TO samples;
CREATE TABLE hourly_v3 (
    series_id INTEGER NOT NULL, ts INTEGER NOT NULL, n INTEGER NOT NULL,
    value REAL, min REAL, max REAL, p95 REAL,
    PRIMARY KEY (ts, series_id)
) WITHOUT ROWID;
INSERT INTO hourly_v3 SELECT series_id, ts, n, value, min, max, p95 FROM hourly;
DROP TABLE hourly;
ALTER TABLE hourly_v3 RENAME TO hourly;
""",
    4: """
ALTER TABLE findings ADD COLUMN held TEXT;
ALTER TABLE findings ADD COLUMN last_held INTEGER;
""",
}


class StoreError(Exception):
    pass


class StoreTooNew(StoreError):
    pass


@dataclass(frozen=True, slots=True)
class Event:
    ts: int
    source: str
    kind: str
    subject_key: str = ""
    data: dict[str, Any] | None = None


@dataclass(frozen=True, slots=True)
class Note:
    ts: int
    text: str


@dataclass(frozen=True, slots=True)
class TrackedFinding:
    """A finding as the monitor tracks it over time (the ``findings`` table)."""

    key: str
    rule_id: str
    subject: str
    title: str
    severity: str
    state: str  # "open" or "resolved"
    first_seen: int
    last_seen: int
    muted: bool
    muted_until: str | None
    resolved_at: int | None
    times_opened: int
    held: str | None = None  # why the check could not confirm or clear it at the last run
    last_held: int | None = None


RESOLVE_AFTER = DAY  # an open finding not seen for this long is resolved


def utc_now() -> int:
    return int(time.time())


def iso(ts: int) -> str:
    return datetime.fromtimestamp(ts, UTC).strftime("%Y%m%dT%H%M%SZ")


class Store:
    """Open with ``Store(path)`` to write (the monitor) or ``Store(path, readonly=True)``."""

    def __init__(
        self,
        path: Path,
        *,
        readonly: bool = False,
        min_free_bytes: int = MIN_FREE_BYTES,
        free_bytes=None,  # for tests: callable returning free bytes on the drive
    ) -> None:
        self.path = Path(path)
        self.readonly = readonly
        self.min_free_bytes = min_free_bytes
        self._free_bytes = free_bytes or (lambda: shutil.disk_usage(self.path.parent).free)
        self.warnings: list[str] = []
        self._series_ids: dict[Series, int] = {}
        self.db = self._open()

    # --- opening ----------------------------------------------------------------

    def _connect(self) -> sqlite3.Connection:
        if self.readonly:
            if not self.path.exists():
                raise StoreError(f"{self.path} does not exist yet; the monitor creates it.")
            db = sqlite3.connect(f"{self.path.as_uri()}?mode=ro", uri=True, timeout=10)
        else:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            db = sqlite3.connect(self.path, timeout=10)
            try:
                db.execute("PRAGMA journal_mode=WAL")
                db.execute("PRAGMA synchronous=NORMAL")
            except sqlite3.DatabaseError:
                db.close()  # Windows cannot move a file that is still open
                raise
        return db

    def _open(self) -> sqlite3.Connection:
        db = None
        try:
            db = self._connect()
            version = self._check(db, full=not self.readonly)
        except sqlite3.DatabaseError as exc:
            if db is not None:
                db.close()
            if self.readonly:
                raise StoreError(f"{self.path} could not be read: {exc}") from None
            self._move_aside(str(exc))
            db = self._connect()
            version = 0
        if version > SCHEMA_VERSION:
            db.close()
            raise StoreTooNew(
                f"{self.path} was written by a newer bi-doctor (store version {version}); "
                "upgrade bi-doctor to use it."
            )
        if version == 0 and not self.readonly:
            self._create(db)
        elif version < SCHEMA_VERSION and not self.readonly:
            self._migrate(db, version)
        elif version < SCHEMA_VERSION:
            db.close()
            raise StoreError(f"{self.path} is an older store version; the monitor upgrades it.")
        return db

    @staticmethod
    def _check(db: sqlite3.Connection, full: bool = True) -> int:
        """Store version of the file (0 for a new, empty file). Raises DatabaseError if damaged.
        ``full``: also read the whole file (``PRAGMA quick_check``); only the monitor does,
        when it starts. Readers (dashboard, app, status, reports) skip it: it reads about
        150 MB on a PC that is recording, and a damaged page shows up when it is read."""
        tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if not tables:
            return 0
        if "meta" not in tables:
            raise sqlite3.DatabaseError("not a bi-doctor store (no meta table)")
        row = db.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()
        if not row:
            raise sqlite3.DatabaseError("no store version")
        if full:
            result = db.execute("PRAGMA quick_check").fetchone()
            if not result or result[0] != "ok":
                found = result[0] if result else "?"
                raise sqlite3.DatabaseError(f"integrity check failed: {found}")
        return int(row[0])

    def _move_aside(self, reason: str) -> None:
        stamp = iso(utc_now())
        bad = self.path.with_name(f"{self.path.name}.bad-{stamp}")
        for suffix in ("", "-wal", "-shm"):
            p = Path(str(self.path) + suffix)
            if p.exists():
                p.replace(Path(str(bad) + suffix))
        self.warnings.append(
            f"The monitor database was damaged ({reason}); it was moved to {bad.name} and a "
            "new one was started."
        )

    def _create(self, db: sqlite3.Connection) -> None:
        with db:
            db.executescript(SCHEMA)
            db.executemany(
                "INSERT INTO meta (key, value) VALUES (?, ?)",
                [
                    ("schema_version", str(SCHEMA_VERSION)),
                    ("created", str(utc_now())),
                    ("created_by", __version__),
                ],
            )

    def _migrate(self, db: sqlite3.Connection, version: int) -> None:
        with db:
            for v in range(version + 1, SCHEMA_VERSION + 1):
                db.executescript(MIGRATIONS[v])
            db.execute("UPDATE meta SET value=? WHERE key='schema_version'", (str(SCHEMA_VERSION),))

    def close(self) -> None:
        self.db.close()

    def __enter__(self) -> Store:
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    # --- writing (the monitor's writer thread only) -----------------------------

    def _writable(self) -> None:
        if self.readonly:
            raise StoreError("this store was opened read-only")

    def series_id(self, s: Series) -> int:
        sid = self._series_ids.get(s)
        if sid is not None:
            return sid
        row = self.db.execute(
            "SELECT id, unit FROM series WHERE source=? AND subject_key=? AND metric=?",
            (s.source, s.subject_key, s.metric),
        ).fetchone()
        if row:
            sid = row[0]
        else:
            self._writable()
            sid = self.db.execute(
                "INSERT INTO series (source, subject_key, metric, unit) VALUES (?, ?, ?, ?)",
                (s.source, s.subject_key, s.metric, s.unit),
            ).lastrowid
        self._series_ids[s] = sid
        return sid

    def write(self, samples: Iterable[Sample] = (), events: Iterable[Event] = ()) -> int:
        """Store one batch in one transaction. Returns the number of samples stored.

        Below ``min_free_bytes`` free on the drive, samples are dropped (with a warning)
        and events are still stored: they are small and the most important record.
        """
        self._writable()
        samples, events = list(samples), list(events)
        low = bool(samples) and self._free_bytes() < self.min_free_bytes
        if low:
            msg = "Less than 1 GB free on the drive with the monitor data; measurements paused."
            if msg not in self.warnings:
                self.warnings.append(msg)
            samples = []
        with self.db:
            self.db.executemany(
                "INSERT OR REPLACE INTO samples (series_id, ts, n, value, min, max, p95) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                [
                    (self.series_id(s.series), int(s.ts), s.n, s.value, s.min, s.max, s.p95)
                    for s in samples
                ],
            )
            self.db.executemany(
                "INSERT INTO events (ts, source, subject_key, kind, data_json) "
                "VALUES (?, ?, ?, ?, ?)",
                [
                    (
                        int(e.ts),
                        e.source,
                        e.subject_key,
                        e.kind,
                        json.dumps(e.data or {}, sort_keys=True),
                    )
                    for e in events
                ],
            )
        return len(samples)

    def add_note(self, text: str, ts: int | None = None) -> None:
        self._writable()
        with self.db:
            self.db.execute("INSERT INTO notes (ts, text) VALUES (?, ?)", (ts or utc_now(), text))

    def snapshot(self, kind: str, data: Any, ts: int | None = None) -> bool:
        """Store a snapshot of ``data`` if it differs from the latest one of ``kind``.

        Returns True when stored (the first snapshot, or a change). Only the latest
        ``SNAPSHOTS_KEEP`` full snapshots per kind are kept; record the change itself as
        an event if it must be kept longer.
        """
        self._writable()
        text = json.dumps(data, sort_keys=True, default=str)
        digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
        last = self.db.execute(
            "SELECT hash FROM snapshots WHERE kind=? ORDER BY ts DESC, id DESC LIMIT 1", (kind,)
        ).fetchone()
        if last and last[0] == digest:
            return False
        with self.db:
            self.db.execute(
                "INSERT INTO snapshots (ts, kind, hash, data_json) VALUES (?, ?, ?, ?)",
                (ts or utc_now(), kind, digest, text),
            )
            self.db.execute(
                "DELETE FROM snapshots WHERE kind=? AND id NOT IN "
                "(SELECT id FROM snapshots WHERE kind=? ORDER BY ts DESC, id DESC LIMIT ?)",
                (kind, kind, SNAPSHOTS_KEEP),
            )
        return True

    # --- findings over time ----------------------------------------------------------

    def update_findings(
        self,
        seen: Iterable[dict[str, Any]],
        now: int,
        resolve_after: int = RESOLVE_AFTER,
        held_rules: dict[str, str] | None = None,
        held_keys: dict[str, str] | None = None,
    ) -> dict[str, list[str]]:
        """Record one evaluation of the checks (``Finding.to_dict()`` items).

        A new key opens a finding; a resolved one seen again opens it again; an open
        one not seen for ``resolve_after`` seconds is resolved. Opening and resolving
        are also stored as events. Returns the keys opened and resolved.

        `held_rules` (check ID -> reason) and `held_keys` (finding key -> reason) name
        checks that could not look this time (no log, no live camera list...). Their open
        findings are held: not resolved, and the 24 hours start again only once the check
        can look and does not see them. A gap in the data never clears a finding.
        """
        self._writable()
        now = int(now)
        current = {f.key: f for f in self.findings()}
        seen_keys: set[str] = set()
        opened: list[str] = []
        resolved: list[str] = []
        events: list[Event] = []
        with self.db:
            for f in seen:
                key = str(f["key"])
                if key in seen_keys:
                    continue
                seen_keys.add(key)
                vals = (
                    str(f["rule_id"]),
                    str(f.get("subject") or ""),
                    str(f.get("title") or ""),
                    str(f.get("severity") or ""),
                    int(bool(f.get("muted"))),
                    f.get("muted_until"),
                )
                old = current.get(key)
                if old is not None and old.state == "open":
                    self.db.execute("UPDATE findings SET held=NULL WHERE key=?", (key,))
                if old is None:
                    self.db.execute(
                        "INSERT INTO findings (key, rule_id, subject, title, severity, muted, "
                        "muted_until, first_seen, last_seen, state) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'open')",
                        (key, *vals, now, now),
                    )
                elif old.state != "open":
                    self.db.execute(
                        "UPDATE findings SET rule_id=?, subject=?, title=?, severity=?, muted=?, "
                        "muted_until=?, first_seen=?, last_seen=?, state='open', "
                        "resolved_at=NULL, times_opened=times_opened+1 WHERE key=?",
                        (*vals, now, now, key),
                    )
                else:
                    self.db.execute(
                        "UPDATE findings SET rule_id=?, subject=?, title=?, severity=?, muted=?, "
                        "muted_until=?, last_seen=? WHERE key=?",
                        (*vals, now, key),
                    )
                    continue
                opened.append(key)
                events.append(
                    Event(now, "findings", "finding_opened", key,
                          {"rule_id": vals[0], "severity": vals[3], "muted": bool(vals[4])})
                )  # fmt: skip
            held_rules, held_keys = held_rules or {}, held_keys or {}
            for f in current.values():
                if f.state != "open" or f.key in seen_keys:
                    continue
                reason = held_keys.get(f.key) or held_rules.get(f.rule_id)
                if reason:
                    self.db.execute(
                        "UPDATE findings SET held=?, last_held=? WHERE key=?", (reason, now, f.key)
                    )
                    continue
                checked_since = max(f.last_seen, f.last_held or 0)
                if f.held:  # the check can look again: the 24 hours start now
                    self.db.execute(
                        "UPDATE findings SET held=NULL, last_held=? WHERE key=?", (now, f.key)
                    )
                    checked_since = now
                if checked_since <= now - resolve_after:
                    self.db.execute(
                        "UPDATE findings SET state='resolved', resolved_at=? WHERE key=?",
                        (now, f.key),
                    )
                    resolved.append(f.key)
                    events.append(
                        Event(now, "findings", "finding_resolved", f.key, {"rule_id": f.rule_id})
                    )
        if events:
            self.write(events=events)
        return {"opened": opened, "resolved": resolved}

    def findings(self, state: str | None = None) -> list[TrackedFinding]:
        sql = (
            "SELECT key, rule_id, subject, title, severity, state, first_seen, last_seen, muted, "
            "muted_until, resolved_at, times_opened, held, last_held FROM findings"
        )
        args: tuple[Any, ...] = ()
        if state is not None:
            sql += " WHERE state=?"
            args = (state,)
        sql += " ORDER BY first_seen, key"
        return [
            TrackedFinding(r[0], r[1], r[2], r[3], r[4], r[5], r[6], r[7], bool(r[8]), r[9],
                           r[10], r[11], r[12], r[13])
            for r in self.db.execute(sql, args)
        ]  # fmt: skip

    # --- hourly summaries and retention -------------------------------------------

    def _meta(self, key: str) -> str | None:
        row = self.db.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        return row[0] if row else None

    def _set_meta(self, key: str, value: str) -> None:
        self.db.execute("INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)", (key, value))

    def rollup(self, now: int | None = None, max_hours: int = 24 * 400) -> int:
        """Summarise finished hours into ``hourly``. Returns the number of hours done.

        The hourly mean is weighted by each minute's count; min and max are exact;
        the hourly 95th percentile is the 95th percentile of the minutes' values.
        """
        self._writable()
        now = utc_now() if now is None else now
        last_full = (now - ROLLUP_MARGIN) // HOUR * HOUR  # start of the first unfinished hour
        done = self._meta("hourly_done_until")
        start = int(done) if done else None
        if start is None:
            row = self.db.execute("SELECT MIN(ts) FROM samples").fetchone()
            if not row or row[0] is None:
                return 0
            start = row[0] // HOUR * HOUR
        hours = 0
        while start < last_full and hours < max_hours:
            rows = self.db.execute(
                "SELECT series_id, n, value, min, max, p95 FROM samples "
                "WHERE ts >= ? AND ts < ? ORDER BY series_id",
                (start, start + HOUR),
            ).fetchall()
            groups: dict[int, list[tuple]] = {}
            for r in rows:
                groups.setdefault(r[0], []).append(r)
            out = []
            for sid, rs in groups.items():
                n = sum(r[1] for r in rs)
                with_value = [r for r in rs if r[2] is not None]
                weight = sum(r[1] for r in with_value)
                mean = sum(r[2] * r[1] for r in with_value) / weight if weight else None
                mins = [r[3] for r in rs if r[3] is not None]
                maxs = [r[4] for r in rs if r[4] is not None]
                p95s = [r[5] if r[5] is not None else r[2] for r in with_value]
                out.append(
                    (sid, start, n, mean, min(mins, default=None), max(maxs, default=None),
                     percentile(p95s, 95))
                )  # fmt: skip
            with self.db:
                self.db.executemany(
                    "INSERT OR REPLACE INTO hourly (series_id, ts, n, value, min, max, p95) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?)",
                    out,
                )
                start += HOUR
                self._set_meta("hourly_done_until", str(start))
            hours += 1
        return hours

    def prune(self, retention_days: int, now: int | None = None) -> dict[str, int]:
        """Delete data past its retention. Returns rows deleted per table."""
        self._writable()
        now = utc_now() if now is None else now
        deleted = {}
        with self.db:
            deleted["samples"] = self.db.execute(
                "DELETE FROM samples WHERE ts < ?", (now - retention_days * DAY,)
            ).rowcount
            deleted["hourly"] = self.db.execute(
                "DELETE FROM hourly WHERE ts < ?", (now - HOURLY_KEEP_DAYS * DAY,)
            ).rowcount
            deleted["events"] = self.db.execute(
                "DELETE FROM events WHERE ts < ?", (now - EVENTS_KEEP_DAYS * DAY,)
            ).rowcount
            deleted["notes"] = self.db.execute(
                "DELETE FROM notes WHERE ts < ?", (now - NOTES_KEEP_DAYS * DAY,)
            ).rowcount
        return deleted

    def checkpoint(self) -> None:
        """Fold the write-ahead log back into the file (keeps the -wal file small)."""
        self.db.execute("PRAGMA wal_checkpoint(TRUNCATE)")

    # --- reading -----------------------------------------------------------------

    def samples(
        self,
        metric: str,
        subject_key: str | None = None,
        since: int | None = None,
        until: int | None = None,
        *,
        hourly: bool = False,
        source: str | None = None,
    ) -> list[Sample]:
        """Samples of ``metric`` (optionally one subject or source) in [since, until)."""
        table = "hourly" if hourly else "samples"
        sql = (
            f"SELECT s.source, s.subject_key, s.metric, s.unit, x.ts, x.n, x.value, x.min, "  # noqa: S608 - fixed table name
            f"x.max, x.p95 FROM {table} x JOIN series s ON s.id = x.series_id WHERE s.metric = ?"
        )
        args: list[Any] = [metric]
        for col, val in (("s.subject_key", subject_key), ("s.source", source)):
            if val is not None:
                sql += f" AND {col} = ?"
                args.append(val)
        if since is not None:
            sql += " AND x.ts >= ?"
            args.append(since)
        if until is not None:
            sql += " AND x.ts < ?"
            args.append(until)
        sql += " ORDER BY s.subject_key, x.ts"
        return [
            Sample(Series(r[0], r[1], r[2], r[3]), r[4], r[5], r[6], r[7], r[8], r[9])
            for r in self.db.execute(sql, args)
        ]

    def events(
        self,
        kind: str | None = None,
        since: int | None = None,
        until: int | None = None,
        subject_key: str | None = None,
    ) -> list[Event]:
        sql = "SELECT ts, source, kind, subject_key, data_json FROM events WHERE 1=1"
        args: list[Any] = []
        for col, op, val in (
            ("kind", "=", kind),
            ("subject_key", "=", subject_key),
            ("ts", ">=", since),
            ("ts", "<", until),
        ):
            if val is not None:
                sql += f" AND {col} {op} ?"
                args.append(val)
        sql += " ORDER BY ts, id"
        return [Event(r[0], r[1], r[2], r[3], json.loads(r[4])) for r in self.db.execute(sql, args)]

    def notes(self, since: int | None = None, until: int | None = None) -> list[Note]:
        lo, hi = since if since is not None else 0, until if until is not None else 2**62
        rows = self.db.execute(
            "SELECT ts, text FROM notes WHERE ts >= ? AND ts < ? ORDER BY ts, id", (lo, hi)
        )
        return [Note(r[0], r[1]) for r in rows]

    def latest_snapshot(self, kind: str) -> tuple[int, Any] | None:
        row = self.db.execute(
            "SELECT ts, data_json FROM snapshots WHERE kind=? ORDER BY ts DESC, id DESC LIMIT 1",
            (kind,),
        ).fetchone()
        return (row[0], json.loads(row[1])) if row else None

    def latest_sample_ts(self) -> int | None:
        return self.db.execute("SELECT MAX(ts) FROM samples").fetchone()[0]

    def first_sample_ts(self) -> int | None:
        """The oldest per-minute sample: how far back the minute-level data goes."""
        return self.db.execute("SELECT MIN(ts) FROM samples").fetchone()[0]

    def has_metric_since(self, source: str, metric: str, since: int) -> bool:
        """Whether a series of ``source`` and ``metric`` has an hourly or minute sample at
        or after ``since``."""
        for table in ("samples", "hourly"):
            row = self.db.execute(
                f"SELECT 1 FROM {table} x JOIN series s ON s.id = x.series_id "  # noqa: S608 - fixed names
                "WHERE s.source = ? AND s.metric = ? AND x.ts >= ? LIMIT 1",
                (source, metric, since),
            ).fetchone()
            if row is not None:
                return True
        return False

    def first_hourly_ts(self) -> int | None:
        """The oldest hourly summary: how far back the monitor's history goes."""
        return self.db.execute("SELECT MIN(ts) FROM hourly").fetchone()[0]

    def has_source_since(self, source: str, since: int) -> bool:
        """Whether ``source`` (ping, api, perf...) has a sample at or after ``since``."""
        row = self.db.execute(
            "SELECT 1 FROM samples x JOIN series s ON s.id = x.series_id "
            "WHERE s.source = ? AND x.ts >= ? LIMIT 1",
            (source, since),
        ).fetchone()
        return row is not None

    def series_list(self) -> list[Series]:
        """Every series the store knows, by source, subject and metric."""
        rows = self.db.execute(
            "SELECT source, subject_key, metric, unit FROM series "
            "ORDER BY source, subject_key, metric"
        )
        return [Series(r[0], r[1], r[2], r[3]) for r in rows]

    def samples_grid(
        self, since: int, until: int, step: int, *, hourly: bool = False
    ) -> list[Sample]:
        """Every series' samples in [since, until), summarised in SQLite per ``step``
        seconds: count-weighted mean, lowest min, highest max, highest p95, total count.
        One Sample per series and step, with ``ts`` the start of the step."""
        table = "hourly" if hourly else "samples"
        sql = (
            "SELECT s.source, s.subject_key, s.metric, s.unit, (x.ts - ?) / ? * ? + ?, "  # noqa: S608 - fixed table name
            "SUM(x.n), SUM(x.n * x.value) / SUM(x.n), MIN(x.min), MAX(x.max), MAX(x.p95) "
            f"FROM {table} x JOIN series s ON s.id = x.series_id "
            "WHERE x.ts >= ? AND x.ts < ? AND x.value IS NOT NULL AND x.n > 0 "
            "GROUP BY x.series_id, 5"
        )
        args = (since, step, step, since, since, until)
        return [
            Sample(Series(r[0], r[1], r[2], r[3]), r[4], r[5], r[6], r[7], r[8], r[9])
            for r in self.db.execute(sql, args)
        ]

    def sample_minutes(
        self, since: int, until: int, source: str | None = None, *, hourly: bool = False
    ) -> list[int]:
        """The start times that have at least one sample (of ``source``, if given), sorted:
        where the monitor (or that source) was recording."""
        table = "hourly" if hourly else "samples"
        sql = f"SELECT DISTINCT x.ts FROM {table} x"  # noqa: S608 - fixed table name
        args: list[Any] = []
        if source is not None:
            sql += " JOIN series s ON s.id = x.series_id WHERE s.source = ? AND"
            args.append(source)
        else:
            sql += " WHERE"
        sql += " x.ts >= ? AND x.ts < ? ORDER BY x.ts"
        return [r[0] for r in self.db.execute(sql, [*args, since, until])]

    def info(self) -> dict[str, Any]:
        """Size and row counts, for 'bidoctor monitor status'."""
        counts = {
            t: self.db.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]  # noqa: S608 - fixed names
            for t in ("series", "samples", "hourly", "events", "snapshots", "notes", "findings")
        }
        size = sum(
            Path(str(self.path) + s).stat().st_size
            for s in ("", "-wal")
            if Path(str(self.path) + s).exists()
        )
        return {"path": str(self.path), "bytes": size, "rows": counts, "version": SCHEMA_VERSION}


def default_path(paths) -> Path:
    return paths.data / DB_NAME
