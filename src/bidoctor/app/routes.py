"""What the app's server answers. Each route gets the App and the request's arguments and
returns (HTTP status, JSON value). Everything here reads; nothing changes Blue Iris,
Windows or the cameras."""

from __future__ import annotations

import json
import re
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from bidoctor import __version__
from bidoctor.core import timefmt

SEVERITIES = ("critical", "high", "medium", "low", "info")
TASK_CHECK_EVERY = 60.0  # schtasks is slow; the page asks every minute
_task_cache: dict[str, Any] = {}


def _task_installed(now: float) -> bool | None:
    if now - _task_cache.get("at", 0.0) >= TASK_CHECK_EVERY:
        from bidoctor.monitor import task

        _task_cache.update(at=now, value=task.is_installed())
    return _task_cache.get("value")


def status(app, args: dict[str, Any]) -> tuple[int, Any]:
    """The header: is the monitor running, how new is its data, what is open."""
    from bidoctor.monitor.runtime import is_alive, read_heartbeat
    from bidoctor.monitor.store import Store, StoreError, default_path

    now = time.time()
    hb = read_heartbeat(app.paths.data)
    if not hb:
        state = "never"
    elif is_alive(hb, now):
        state = "running"
    else:
        state = "stopped"
    out: dict[str, Any] = {
        "version": __version__,
        "clock": timefmt.current(),
        "now": int(now),
        "monitor": {
            "state": state,
            "updated": (hb or {}).get("updated"),
            "stopped": (hb or {}).get("stopped"),
            "task_installed": _task_installed(now),
        },
        "newest_sample": None,
        "findings": {s: 0 for s in SEVERITIES},
        "store_error": None,
    }
    db = default_path(app.paths)
    if db.exists():
        try:
            with Store(db, readonly=True) as st:
                out["newest_sample"] = st.latest_sample_ts()
                for f in st.findings():
                    if f.state == "open" and not f.muted:
                        out["findings"][f.severity] = out["findings"].get(f.severity, 0) + 1
        except (StoreError, OSError) as exc:
            out["store_error"] = str(exc)
    return 200, out


DASHBOARD_KEEP = 60.0  # seconds a built document is reused (several windows, quick reloads)
_dashboard_cache: dict[int, tuple[float, dict[str, Any]]] = {}
_dashboard_lock = threading.Lock()


def dashboard(app, args: dict[str, Any]) -> tuple[int, Any]:
    """The dashboard document (the same as ``bidoctor dashboard`` makes), built from the
    store when asked, read-only. ``days``: the longest range, 8 to 365 (default 30)."""
    from bidoctor.cli.dashboard_cmd import _connections, _names
    from bidoctor.dashboard import data
    from bidoctor.monitor.store import Store, StoreError, StoreTooNew, default_path

    try:
        days = int(args.get("days") or 30)
    except ValueError:
        return 400, {"error": "days must be a whole number"}
    if not data.MIN_DAYS <= days <= data.MAX_DAYS:
        return 400, {"error": f"days must be from {data.MIN_DAYS} to {data.MAX_DAYS}"}
    db = default_path(app.paths)
    if not db.exists():
        return 404, {"error": "The monitor has not recorded anything yet. Install it with "
                     "bidoctor monitor install, or wait a few minutes."}  # fmt: skip
    with _dashboard_lock:  # one build at a time: each takes a few seconds
        now = time.monotonic()
        hit = _dashboard_cache.get(days)
        if hit and now - hit[0] < DASHBOARD_KEEP:
            return 200, hit[1]
        try:
            with Store(db, readonly=True) as st:
                doc = data.build(st, names=_names(), connections=_connections(app.paths), days=days)
        except StoreTooNew as exc:
            return 409, {"error": str(exc)}
        except StoreError as exc:
            return 500, {"error": f"The monitor's data could not be read: {exc}"}
        doc["links"] = []  # the app opens reports itself, not as files beside a page
        _dashboard_cache.clear()
        _dashboard_cache[days] = (now, doc)
    return 200, doc


# ---- findings and reports ---------------------------------------------------------

RESOLVED_DAYS = 30  # resolved findings listed for this long
MAX_REPORT_BYTES = 8 * 1024 * 1024
# The only report files the app opens: names as bi-doctor writes them, so no path can
# lead anywhere else (no "..", no other folder, no other file).
REPORT_PATHS = (
    ("scan", re.compile(r"^(scan-(\d{8})-(\d{6}))/findings\.html$")),
    ("daily", re.compile(r"^daily/((\d{4})-(\d{2})-(\d{2}))/daily\.html$")),
    ("crash", re.compile(r"^crashes/((\d{8})-(\d{6}))/crash\.html$")),
)


def _report_kind(rel: str) -> tuple[str, int] | None:
    """(kind, local time as UTC seconds) of an allowed report path, else None."""
    for kind, pattern in REPORT_PATHS:
        m = pattern.match(rel)
        if m:
            stamp = "".join(m.groups()[1:])
            fmt = "%Y%m%d" if kind == "daily" else "%Y%m%d%H%M%S"
            try:
                return kind, int(datetime.strptime(stamp, fmt).timestamp())
            except ValueError:
                return None
    return None


def _report_file(app, rel: str) -> Path | None:
    """The file for an allowed report path, never through a link."""
    if _report_kind(rel) is None:
        return None
    root = app.paths.reports
    p = root
    for part in rel.split("/"):
        p = p / part
        if p.is_symlink() or p.is_junction():
            return None
    return p if p.is_file() else None


def reports(app, args: dict[str, Any]) -> tuple[int, Any]:
    """Scan reports, daily reports and crash pages, newest first."""
    root = app.paths.reports
    found: list[dict[str, Any]] = []
    candidates: list[str] = []
    if root.is_dir():
        for d in root.iterdir():
            if d.name.startswith("scan-"):
                candidates.append(f"{d.name}/findings.html")
        for sub, name in (("daily", "daily.html"), ("crashes", "crash.html")):
            if (root / sub).is_dir() and not (root / sub).is_symlink():
                candidates += [f"{sub}/{d.name}/{name}" for d in (root / sub).iterdir()]
    for rel in candidates:
        kind = _report_kind(rel)
        if kind and _report_file(app, rel):
            found.append({"kind": kind[0], "ts": kind[1], "path": rel})
    found.sort(key=lambda r: r["ts"], reverse=True)
    return 200, {"reports": found[:500]}


def report(app, args: dict[str, Any]) -> tuple[int, Any]:
    """One report's HTML (shown in the app without scripts)."""
    rel = str(args.get("path") or "")
    p = _report_file(app, rel)
    if p is None:
        return 404, {"error": "No such report."}
    if p.stat().st_size > MAX_REPORT_BYTES:
        return 413, {"error": "This report is too large to show here."}
    return 200, {"path": rel, "html": p.read_text("utf-8", errors="replace")}


TEXT_SCANS = 5  # finding texts are looked for in this many of the newest scans


def _recent_scans(app) -> list[tuple[str, dict[str, Any]]]:
    """The newest scans' findings.json documents, newest first, as (folder, document)."""
    root = app.paths.reports
    if not root.is_dir():
        return []
    names = sorted(
        (d.name for d in root.iterdir() if _report_kind(f"{d.name}/findings.html")),
        reverse=True,
    )
    out = []
    for name in names[: TEXT_SCANS * 2]:  # a few damaged or missing files are skipped
        f = root / name / "findings.json"
        if f.is_symlink() or not f.is_file() or f.stat().st_size > MAX_REPORT_BYTES:
            continue
        try:
            doc = json.loads(f.read_text("utf-8"))
        except OSError, ValueError:
            continue
        if isinstance(doc, dict) and doc.get("schema") == "bi-doctor/findings":
            out.append((name, doc))
            if len(out) == TEXT_SCANS:
                break
    return out


def findings(app, args: dict[str, Any]) -> tuple[int, Any]:
    """The monitor's findings over time, with each one's text (what, evidence, fix)
    from the newest scan; without a monitor, the newest scan's findings."""
    from bidoctor.analysis.usage import usage_counts
    from bidoctor.monitor.store import Store, StoreError, default_path
    from bidoctor.rules.engine import iter_rules

    scans = _recent_scans(app)
    scan = scans[0] if scans else None
    texts: dict[str, dict[str, Any]] = {}
    # Each finding's text from the newest scan that has it: a scan without the network
    # test, for example, has no network findings.
    for folder, doc in scans:
        for f in doc.get("findings") or []:
            if isinstance(f, dict) and f.get("key") and str(f["key"]) not in texts:
                texts[str(f["key"])] = {
                    k: f.get(k) for k in ("summary", "evidence", "fix", "category", "docs",
                                          "title", "subject", "severity", "rule_id", "muted")
                } | {"scan": folder, "finished": doc.get("finished")}  # fmt: skip
    out: list[dict[str, Any]] = []
    usage: list[dict[str, Any]] = []
    source = "scan"
    db = default_path(app.paths)
    if db.exists():
        try:
            with Store(db, readonly=True) as st:
                tracked = st.findings()
                usage = usage_counts(st, int(time.time()), known={r.rule_id for r in iter_rules()})
            source = "monitor"
        except StoreError, OSError:
            tracked = []
        cutoff = time.time() - RESOLVED_DAYS * 86400
        for f in tracked:
            if f.state != "open" and (f.resolved_at or f.last_seen) < cutoff:
                continue
            out.append({
                "key": f.key, "rule_id": f.rule_id, "title": f.title, "subject": f.subject,
                "severity": f.severity, "state": f.state, "first_seen": f.first_seen,
                "last_seen": f.last_seen, "resolved_at": f.resolved_at,
                "times_opened": f.times_opened, "muted": f.muted, "held": f.held,
                "text": texts.get(f.key),
            })  # fmt: skip
    if source == "scan":
        found = (scan[1].get("findings") or []) if scan else []
        newest = {str(f.get("key")) for f in found if isinstance(f, dict)}
        for key, t in texts.items():
            if key not in newest:
                continue  # without a monitor, only what the newest scan found
            out.append({"key": key, "rule_id": t.get("rule_id"), "title": t.get("title"),
                        "subject": t.get("subject"), "severity": t.get("severity"),
                        "state": "open", "muted": bool(t.get("muted")), "text": t})  # fmt: skip
    scan_info = None
    if scan:
        scan_info = {"folder": scan[0], "finished": scan[1].get("finished"),
                     "path": f"{scan[0]}/findings.html"}  # fmt: skip
    return 200, {"source": source, "scan": scan_info, "findings": out, "usage": usage}


# ---- scans ------------------------------------------------------------------------

_scan_lock = threading.Lock()
_scan: dict[str, Any] = {"job": None}


def scan_running() -> bool:
    job = _scan["job"]
    return bool(job and job.running)


def scan_state(app, args: dict[str, Any]) -> tuple[int, Any]:
    """The scan running now, or the last one this app ran (or nothing)."""
    job = _scan["job"]
    return 200, {"scan": job.state() if job else None}


def scan_start(app, args: dict[str, Any]) -> tuple[int, Any]:
    """Start ``bidoctor scan``. ``network``: false skips the network test; ``seconds``:
    its length (10 to 300; the config's default when not given)."""
    from bidoctor.app import scan_job

    seconds: int | None = None
    if args.get("network") is False:
        seconds = 0
    elif args.get("seconds") is not None:
        s = args["seconds"]
        lo, hi = scan_job.SECONDS_RANGE
        if not isinstance(s, int) or isinstance(s, bool) or not lo <= s <= hi:
            return 400, {"error": f"seconds must be a whole number from {lo} to {hi}"}
        seconds = s
    with _scan_lock:
        job = _scan["job"]
        if job and job.running:
            return 409, {"error": "A scan is already running.", "scan": job.state()}
        job = scan_job.ScanJob(scan_job.scan_command(app.paths.root, seconds), app.paths.reports)
        _scan["job"] = job
        job.start()
    return 200, {"scan": job.state()}


def scan_stop(app, args: dict[str, Any]) -> tuple[int, Any]:
    job = _scan["job"]
    if not job or not job.stop():
        return 409, {"error": "No scan is running."}
    return 200, {"scan": job.state()}


# ---- setup and notes ----------------------------------------------------------------
# The same settings as bidoctor setup, saved with the same code (config.save), so the
# file stays the same whichever way it was edited. Nothing in Blue Iris is changed.


def _read_tree():
    from bidoctor.discovery import registry

    return registry.read_windows_registry()


def _cameras() -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
    """Blue Iris's enabled cameras and its location, read from its settings."""
    from bidoctor.discovery import model, registry

    try:
        bi = model.from_tree(_read_tree())
    except registry.RegistryNotFound:
        return [], None
    cams = [{"key": c.short_name, "name": c.name, "address": c.ip}
            for c in bi.cameras if c.enabled]  # fmt: skip
    loc = None
    if bi.location.latitude is not None and bi.location.longitude is not None:
        loc = {"latitude": bi.location.latitude, "longitude": bi.location.longitude}
    return cams, loc


def setup_get(app, args: dict[str, Any]) -> tuple[int, Any]:
    from bidoctor.core import config

    try:
        cfg = config.load(app.paths)
    except config.ConfigError as exc:
        return 409, {"error": str(exc)}
    cams, bi_loc = _cameras()
    loc = cfg.location
    return 200, {
        "cameras": cams,
        "connections": {c["key"]: cfg.connections.get(c["key"], "unknown") for c in cams},
        "location": (
            {
                "latitude": loc.latitude,
                "longitude": loc.longitude,
                "source": loc.source,
                "zip": loc.zip,
            }
            if loc
            else None
        ),  # fmt: skip
        "blue_iris_location": bi_loc,
        "clock": cfg.clock,
    }


def setup_save(app, args: dict[str, Any]) -> tuple[int, Any]:
    """Save camera tags, the location and the clock. ``location``: a US ZIP code or
    "latitude, longitude"; empty keeps the one saved (or Blue Iris's, if none is)."""
    from bidoctor.core import config, timefmt, zipcodes
    from bidoctor.core.config import Location
    from bidoctor.core.setup_wizard import parse_location

    try:
        cfg = config.load(app.paths)
    except config.ConfigError as exc:
        return 409, {"error": str(exc)}
    cams, bi_loc = _cameras()
    known = {c["key"] for c in cams}
    conns = args.get("connections") or {}
    if not isinstance(conns, dict):
        return 400, {"error": "connections must be an object"}
    for key, value in conns.items():
        if key not in known:
            return 400, {"error": f"No camera called {key!r} in Blue Iris."}
        if value not in ("wired", "wifi", "unknown"):
            return 400, {"error": f"{key}: answer wired, wifi or unknown"}
    clock = args.get("clock", cfg.clock)
    if clock not in timefmt.CLOCKS:
        return 400, {"error": "clock must be 24h or 12h"}
    text = str(args.get("location") or "").strip()
    location = cfg.location
    if text:
        zip_code = zipcodes.normalise(text)
        if zip_code:
            point = zipcodes.lookup(zip_code)
            if not point:
                return 400, {"error": f"ZIP code {zip_code} is not in bi-doctor's list. Try a "
                             "nearby one, or enter latitude, longitude."}  # fmt: skip
            location = Location(point[0], point[1], "zip", zip_code)
        else:
            location = parse_location(text)
            if location is None:
                return 400, {"error": "Enter a five-digit ZIP code, or two numbers such as "
                             "40.71, -74.01"}  # fmt: skip
    elif location is None and bi_loc:
        location = Location(bi_loc["latitude"], bi_loc["longitude"], "blue-iris")
    for key, value in conns.items():
        if value == "unknown":
            cfg.connections.pop(key, None)
        else:
            cfg.connections[key] = value
    cfg.location, cfg.clock, cfg.setup_done = location, clock, True
    try:
        config.save(cfg, app.paths)
    except config.ConfigError as exc:
        return 409, {"error": str(exc)}
    timefmt.configure(cfg.clock)  # this app's own times; the monitor's at its next start
    return setup_get(app, {})


NOTE_DAYS = 30
MAX_NOTE = 1000


def notes_get(app, args: dict[str, Any]) -> tuple[int, Any]:
    from bidoctor.monitor.store import Store, StoreError, default_path

    db = default_path(app.paths)
    if not db.exists():
        return 200, {"notes": [], "monitor": False}
    try:
        with Store(db, readonly=True) as st:
            notes = st.notes(int(time.time()) - NOTE_DAYS * 86400, None)
    except StoreError as exc:
        return 500, {"error": str(exc)}
    return 200, {"notes": [{"ts": n.ts, "text": n.text} for n in reversed(notes)][:200],
                 "monitor": True}  # fmt: skip


def notes_add(app, args: dict[str, Any]) -> tuple[int, Any]:
    """Add a note to the monitor's timeline, now or at ``time`` ("YYYY-MM-DD HH:MM",
    this PC's local time), as ``bidoctor note`` does."""
    from bidoctor.cli.incident_cmd import _parse_time
    from bidoctor.monitor.store import Store, StoreError, default_path

    text = str(args.get("text") or "").strip()
    if not text:
        return 400, {"error": "Write the note first."}
    if len(text) > MAX_NOTE:
        return 400, {"error": f"A note can be at most {MAX_NOTE} characters."}
    ts = int(time.time())
    when = str(args.get("time") or "").strip()
    if when:
        try:
            ts = _parse_time(when)
        except ValueError as exc:
            return 400, {"error": str(exc)}
        if ts > time.time() + 60:
            return 400, {"error": "A note cannot be in the future."}
    db = default_path(app.paths)
    if not db.exists():
        return 409, {"error": "Notes go on the monitor's timeline; install the monitor first."}
    try:
        with Store(db) as st:
            st.add_note(text, ts)
    except StoreError as exc:
        return 500, {"error": str(exc)}
    return notes_get(app, {})


ROUTES = {
    ("GET", "/api/setup"): setup_get,
    ("POST", "/api/setup"): setup_save,
    ("GET", "/api/notes"): notes_get,
    ("POST", "/api/notes"): notes_add,
    ("GET", "/api/scan"): scan_state,
    ("POST", "/api/scan"): scan_start,
    ("POST", "/api/scan/stop"): scan_stop,
    ("GET", "/api/status"): status,
    ("GET", "/api/dashboard"): dashboard,
    ("GET", "/api/findings"): findings,
    ("GET", "/api/reports"): reports,
    ("GET", "/api/report"): report,
}
