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
from bidoctor.core import config as config_mod
from bidoctor.core.paths import Paths
from bidoctor.core.probe import ProbeResult, Target, probe
from bidoctor.discovery import bilog, events, model, registry, sysinfo, winver
from bidoctor.rules.engine import Context, Finding, RuleError, Severity, run_rules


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

    def counts(self) -> dict[str, int]:
        out = {s.label: 0 for s in Severity}
        for f in self.findings:
            out[f.severity.label] += 1
        return out

    def to_dict(self) -> dict[str, Any]:
        bi = self.context.bi
        s = self.log_stats
        return {
            "bi_doctor": __version__,
            "started": self.started.isoformat(),
            "finished": self.finished.isoformat(),
            "blue_iris_version": bi.version if bi else None,
            "cameras": len(bi.cameras) if bi else 0,
            "counts": self.counts(),
            "findings": [f.to_dict() for f in self.findings],
            "rule_errors": [e.__dict__ for e in self.errors],
            "probes": [p.to_dict() for p in self.context.probes],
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
            targets.append(Target(c.name, c.ip, c.rtsp_port or c.http_port))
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
        info = sysinfo.load(inputs.sysinfo_json) if inputs.sysinfo_json else sysinfo.collect()
    except Exception as exc:
        info = {}
        notes.append(f"Windows information unavailable: {exc}")

    seconds = cfg.scan_ping_seconds if inputs.ping_seconds is None else inputs.ping_seconds
    probes: list[ProbeResult] = []
    if seconds > 0:
        targets = _targets(bi, info, cfg.internet_target)
        say(f"Testing the network to {len(targets)} devices for {seconds} seconds")
        try:
            probes = probe(targets, seconds=seconds)
        except OSError as exc:
            notes.append(f"Network test unavailable: {exc}")

    ctx = Context(
        bi=bi,
        logs=logs,
        history=history,
        sysinfo=info,
        probes=probes,
        config=cfg,
        now=inputs.now,
        tz=inputs.tz,
    )
    say("Checking for problems")
    findings, errors = run_rules(ctx)
    result = ScanResult(started, datetime.now(UTC), findings, errors, ctx, stats, notes=notes)
    if write_report:
        result.report_dir = write_scan_report(result, out_dir or _default_dir(paths, started))
    return result


def _default_dir(paths: Paths | None, started: datetime) -> Path:
    return (paths or Paths.default()).reports / f"scan-{started.astimezone():%Y%m%d-%H%M%S}"


def write_scan_report(result: ScanResult, folder: Path) -> Path:
    from bidoctor.report.findings_html import render

    folder.mkdir(parents=True, exist_ok=True)
    data = result.to_dict()
    (folder / "findings.json").write_text(json.dumps(data, indent=2, default=str), "utf-8")
    (folder / "findings.html").write_text(render(data), "utf-8")
    return folder
