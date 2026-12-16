"""``bidoctor scan``: one-shot diagnosis of a Blue Iris installation."""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, tzinfo
from pathlib import Path
from typing import Any

from bidoctor import __version__
from bidoctor.analysis.logsummary import LogSummary, summarize
from bidoctor.build import build_info
from bidoctor.core import config as config_mod
from bidoctor.core.paths import Paths
from bidoctor.core.probe import ProbeResult, Target, probe
from bidoctor.discovery import bilog, events, model, recordings, registry, sysinfo, winver
from bidoctor.rules.coverage import coverage
from bidoctor.rules.engine import Context, Finding, RuleError, Severity, run_rules

# findings.json format (docs/formats.md). Bump the version on any change that removes or
# renames a field or changes its meaning; adding a field does not need a bump.
FINDINGS_SCHEMA = "bi-doctor/findings"
FINDINGS_SCHEMA_VERSION = 1


@dataclass
class ScanInputs:
    """Where the data comes from. Defaults read this PC; tests pass saved files."""

    tree: registry.Tree | None = None
    log_files: list[Path] | None = None
    events_xml: Path | None = None
    sysinfo_json: Path | None = None
    ping_seconds: int | None = None  # 0 disables the network test
    tz: tzinfo | None = None
    now: datetime | None = None
    api: Any = None  # a saved ApiSnapshot (tests); live scans log in if credentials exist
    use_api: bool = True
    probes: list[ProbeResult] | None = None  # the monitor's ping data, instead of a test
    store: Any = None  # the monitor's store, read-only
    recordings: Any = None  # a Recordings listing (tests); live scans list the folders
    sysinfo: dict[str, Any] | None = None  # a recent Windows settings read: not collected again
    cache: dict[str, Any] | None = None  # work the checks share between runs (the monitor's)


@dataclass
class ScanResult:
    started: datetime
    finished: datetime
    findings: list[Finding]
    errors: list[RuleError]
    context: Context
    log_stats: bilog.LogStats | None
    report_dir: Path | None = None
    notes: list[str] = field(default_factory=list)
    summary: list[str] = field(default_factory=list)  # lines for the top of the report

    @property
    def active(self) -> list[Finding]:
        return [f for f in self.findings if not f.muted]

    @property
    def muted(self) -> list[Finding]:
        return [f for f in self.findings if f.muted]

    def counts(self) -> dict[str, int]:
        """Findings per severity, not counting muted ones (those are under "muted")."""
        out = {s.label: 0 for s in Severity}
        for f in self.active:
            out[f.severity.label] += 1
        out["muted"] = len(self.muted)
        return out

    def to_dict(self) -> dict[str, Any]:
        bi = self.context.bi
        s = self.log_stats
        return {
            "schema": FINDINGS_SCHEMA,
            "schema_version": FINDINGS_SCHEMA_VERSION,
            "bi_doctor": __version__,
            "bi_doctor_build": build_info(),
            "started": self.started.isoformat(),
            "finished": self.finished.isoformat(),
            "blue_iris_version": bi.version if bi else None,
            "cameras": len(bi.cameras) if bi else 0,
            "counts": self.counts(),
            "summary": self.summary,
            "findings": [f.to_dict() for f in self.findings],
            "rule_errors": [e.__dict__ for e in self.errors],
            "probes": [p.to_dict() for p in self.context.probes],
            "api": self.context.api.to_dict() if self.context.api else None,
            "coverage": coverage(self.context),
            "log": {
                "files": s.files,
                "parsed": s.parsed,
                "unparsed": s.errors,
                "first": s.first.isoformat() if s.first else None,
                "last": s.last.isoformat() if s.last else None,
            }
            if s
            else None,
            "notes": self.notes,
        }


def _targets(bi: model.BlueIris, info: dict[str, Any], internet: str) -> list[Target]:
    targets = []
    for c in bi.cameras:
        if c.enabled and c.ip and not c.ip.startswith("127."):
            port = c.rtsp_port or c.http_port
            fallback = c.http_port if c.http_port != port else None
            targets.append(Target(c.name, c.ip, port, fallback))
    gw = info.get("gateway")
    if isinstance(gw, str) and gw and gw != "0.0.0.0":  # noqa: S104 - compared only
        targets.append(Target("Router", gw))
    if internet:
        targets.append(Target("Internet", internet))
    return targets


def run_scan(
    inputs: ScanInputs | None = None,
    *,
    paths: Paths | None = None,
    out_dir: Path | None = None,
    write_report: bool = True,
    progress: Callable[[str], None] | None = None,
) -> ScanResult:
    inputs = inputs or ScanInputs()
    say = progress or (lambda _msg: None)
    started = datetime.now(UTC)
    notes: list[str] = []
    cfg = config_mod.load(paths)

    say("Reading Blue Iris settings")
    tree = inputs.tree if inputs.tree is not None else registry.read_windows_registry()
    bi = model.from_tree(tree, connections=cfg.connections)
    if inputs.tree is None and bi.exe_path:
        v = winver.file_version(bi.exe_path)
        if v:
            bi = model.from_tree(
                tree, exe_version=v, exe_path=bi.exe_path, connections=cfg.connections
            )

    say("Reading Blue Iris log files")
    files = (
        inputs.log_files if inputs.log_files is not None else bilog.log_files(bi.log_path_pattern)
    )
    stats = bilog.LogStats()
    logs: LogSummary | None = summarize(bilog.read_logs(files, stats)) if files else None
    if not files:
        notes.append("No Blue Iris log files found; camera history was not analysed.")
    elif stats.errors:
        notes.append(f"{stats.errors} log lines could not be read and were skipped.")

    say("Reading crash and event history")
    try:
        history = events.load_history(inputs.events_xml)
    except Exception as exc:  # e.g. wevtutil missing or access denied
        history = None
        notes.append(f"Windows event history unavailable: {exc}")

    say("Reading Windows settings")
    try:
        if inputs.sysinfo is not None:
            info = inputs.sysinfo
        else:
            info = sysinfo.load(inputs.sysinfo_json) if inputs.sysinfo_json else sysinfo.collect()
    except Exception as exc:
        info = {}
        notes.append(f"Windows information unavailable: {exc}")

    seconds = cfg.scan_ping_seconds if inputs.ping_seconds is None else inputs.ping_seconds
    probes: list[ProbeResult] = list(inputs.probes or [])
    if inputs.probes is None and seconds > 0:
        targets = _targets(bi, info, cfg.internet_target)
        say(f"Testing the network to {len(targets)} devices for {seconds} seconds")
        try:
            probes = probe(targets, seconds=seconds)
        except OSError as exc:
            notes.append(f"Network test unavailable: {exc}")

    recs = inputs.recordings
    if recs is None and inputs.tree is None:
        say("Listing recording files")
        try:
            recs = recordings.list_folders(bi.storage)
        except OSError as exc:
            notes.append(f"Recording folders could not be listed: {exc}")

    api = inputs.api
    if api is None and inputs.use_api and inputs.tree is None:
        api = _live_api(bi, paths, say, notes)

    ctx = Context(
        bi=bi,
        logs=logs,
        history=history,
        sysinfo=info,
        probes=probes,
        config=cfg,
        now=inputs.now,
        tz=inputs.tz,
        api=api,
        store=inputs.store,
        recordings=recs,
        cache=inputs.cache if inputs.cache is not None else {},
    )
    say("Checking for problems")
    notes.extend(rule_config_notes(cfg))
    findings, errors = run_rules(ctx)
    from bidoctor.rules import network

    result = ScanResult(
        started,
        datetime.now(UTC),
        findings,
        errors,
        ctx,
        stats,
        notes=notes,
        summary=network.summary(ctx),
    )
    if write_report:
        result.report_dir = write_scan_report(result, out_dir or _default_dir(paths, started))
    return result


# Retired checks that another check took over (docs/rules/RETIRED.md).
# NET-006 became a summary line at the top of the report (no check took it over).
REPLACED = {"NET-002": "NET-007", "NET-005": "NET-001", "NET-006": "the report's summary line"}


def rule_config_notes(cfg: config_mod.Config) -> list[str]:
    """Plain-language notes about the ``rules`` section: what is off, and entries that
    do nothing (an unknown or retired check, a threshold the check does not have)."""
    from bidoctor.rules.engine import iter_rules

    known = {r.rule_id: r for r in iter_rules()}
    notes = []
    off = sorted(k for k, s in cfg.rules.items() if not s.enabled and k in known)
    if off:
        notes.append(f"Turned off in config.json: {', '.join(off)}.")
    for key, s in sorted(cfg.rules.items()):
        rule_id = key.split("@")[0]
        r = known.get(rule_id)
        if r is None and rule_id in REPLACED:
            notes.append(
                f"config.json mentions {key}, but {rule_id} was replaced by "
                f"{REPLACED[rule_id]}; ignored. Mute or set the new check instead."
            )
            continue
        if r is None:
            notes.append(f"config.json mentions {key}, but there is no check {rule_id}; ignored.")
            continue
        for name in sorted(set(s.thresholds) - set(r.thresholds)):
            have = ", ".join(sorted(r.thresholds)) or "none"
            notes.append(
                f"config.json sets threshold '{name}' for {rule_id}, which it does not have "
                f"(it has: {have}); ignored."
            )
    return notes


def _live_api(
    bi: model.BlueIris, paths: Paths | None, say: Callable[[str], None], notes: list[str]
):
    from bidoctor.api.client import BlueIrisApi
    from bidoctor.api.snapshot import take_snapshot
    from bidoctor.core import secrets

    try:
        creds = secrets.load(paths)
    except secrets.SecretError as exc:
        notes.append(str(exc))
        return None
    if creds is None:
        notes.append(
            "Live camera checks skipped: no Blue Iris user saved "
            "(run 'bidoctor set-credentials' to add one)."
        )
        return None
    if not bi.web.enabled or not bi.web.port:
        notes.append("Live camera checks skipped: the Blue Iris web server is off.")
        return None
    say("Asking Blue Iris for live camera status")
    snap = take_snapshot(
        BlueIrisApi.local(bi.web.port, creds, paths), recheck_seconds=RECHECK_SECONDS, say=say
    )
    for name, secs in snap.recovered.items():
        notes.append(
            f"{name} had no signal at first, but Blue Iris had it back {secs:.0f} seconds "
            "later (it was reconnecting). Its stream losses are counted in the other checks."
        )
    return snap


# How long a scan keeps looking at a camera that shows no signal before reporting it.
# Blue Iris usually reconnects a dropped camera within about 30 seconds.
RECHECK_SECONDS = 60


def _default_dir(paths: Paths | None, started: datetime) -> Path:
    return (paths or Paths.default()).reports / f"scan-{started.astimezone():%Y%m%d-%H%M%S}"


def write_scan_report(result: ScanResult, folder: Path) -> Path:
    from bidoctor.report.findings_html import render

    folder.mkdir(parents=True, exist_ok=True)
    data = result.to_dict()
    (folder / "findings.json").write_text(json.dumps(data, indent=2, default=str), "utf-8")
    (folder / "findings.html").write_text(render(data), "utf-8")
    return folder
