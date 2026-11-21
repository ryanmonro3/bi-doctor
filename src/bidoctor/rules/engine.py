"""Rules engine: turns discovered facts into findings with evidence and a fix.

A rule is a function decorated with ``@rule(...)`` that receives a ``Context``
and yields ``Finding`` objects. Rules must tolerate missing data (for example
no event history, or no admin rights): they simply yield nothing.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Iterator
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime, tzinfo
from enum import IntEnum
from typing import Any

from bidoctor.analysis.logsummary import LogSummary
from bidoctor.core.config import Config
from bidoctor.core.probe import ProbeResult
from bidoctor.discovery.events import History
from bidoctor.discovery.model import BlueIris, Camera

DOCS_BASE = "https://github.com/ryanmonro3/bi-doctor/blob/main/docs/rules/"


class Severity(IntEnum):
    INFO = 0
    LOW = 1
    MEDIUM = 2
    HIGH = 3

    @property
    def label(self) -> str:
        return self.name.lower()


@dataclass
class Finding:
    rule_id: str
    severity: Severity
    title: str
    summary: str
    evidence: list[str] = field(default_factory=list)
    fix: list[str] = field(default_factory=list)
    category: str = ""
    subject: str | None = None  # camera or folder name, when the finding is about one
    # Stable identity of the thing the finding is about, e.g. "camera:frontgate".
    # Set by the rule (``make(subject_key=...)``) or derived in ``run_rules``.
    subject_key: str = ""

    @property
    def docs(self) -> str:
        return f"{DOCS_BASE}{self.rule_id}.md"

    @property
    def key(self) -> str:
        """Stable identity across scans: rule ID plus subject key, e.g. "NET-001@camera:pool".

        Used to recognise the same finding again (monitor history, muting). It must not
        depend on display names, which users can change.
        """
        return f"{self.rule_id}@{self.subject_key}" if self.subject_key else self.rule_id

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["key"] = self.key
        d["severity"] = self.severity.label
        d["docs"] = self.docs
        return d


@dataclass
class Context:
    bi: BlueIris | None = None
    logs: LogSummary | None = None
    history: History | None = None
    sysinfo: dict[str, Any] = field(default_factory=dict)
    probes: list[ProbeResult] = field(default_factory=list)
    config: Config = field(default_factory=Config)
    now: datetime | None = None  # aware; defaults to the latest log or event time
    tz: tzinfo | None = None  # time zone of the Blue Iris log; default: this PC
    api: Any = None  # bidoctor.api.snapshot.ApiSnapshot when API credentials are saved

    def camera_for_log_name(self, short_name: str) -> Camera | None:
        if not self.bi:
            return None
        for c in self.bi.cameras:
            if c.short_name == short_name or c.name == short_name:
                return c
        return None

    def connection(self, cam: Camera) -> str | None:
        conns = self.config.connections
        return cam.connection or conns.get(cam.short_name) or conns.get(cam.name)

    def aware(self, local: datetime) -> datetime:
        """Attach the log's time zone to a naive local time."""
        if local.tzinfo:
            return local
        if self.tz is not None:
            return local.replace(tzinfo=self.tz)
        return local.astimezone()  # this PC's zone, including daylight saving

    def location(self) -> tuple[float, float, str] | None:
        if self.config.location:
            loc = self.config.location
            return loc.latitude, loc.longitude, "bi-doctor setup"
        if self.bi and self.bi.location.latitude is not None:
            lat, lon = self.bi.location.latitude, self.bi.location.longitude
            if lon is not None:
                return lat, lon, "Blue Iris settings"
        return None

    def current_time(self) -> datetime:
        if self.now:
            return self.now
        candidates = []
        if self.logs and self.logs.last:
            candidates.append(self.aware(self.logs.last))
        if self.history and self.history.last_event:
            candidates.append(self.history.last_event)
        return max(candidates) if candidates else datetime.now(UTC)


@dataclass(frozen=True)
class Rule:
    rule_id: str
    title: str
    category: str
    func: Callable[[Context], Iterable[Finding]]


REGISTRY: dict[str, Rule] = {}


def rule(rule_id: str, title: str, category: str) -> Callable:
    def deco(func: Callable[[Context], Iterable[Finding]]) -> Callable:
        if rule_id in REGISTRY:
            raise ValueError(f"duplicate rule id {rule_id}")
        REGISTRY[rule_id] = Rule(rule_id, title, category, func)
        return func

    return deco


def make(
    rule_id: str,
    severity: Severity,
    summary: str,
    evidence: Iterable[str] = (),
    fix: Iterable[str] = (),
    subject: str | None = None,
    title: str | None = None,
    subject_key: str | None = None,
) -> Finding:
    r = REGISTRY[rule_id]
    return Finding(
        rule_id=rule_id,
        severity=severity,
        title=title or r.title,
        summary=summary,
        evidence=list(evidence),
        fix=list(fix),
        category=r.category,
        subject=subject,
        subject_key=subject_key or "",
    )


DEVICE_PROBES = {"Router": "device:router", "Internet": "device:internet"}


def derive_subject_key(ctx: Context, subject: str | None) -> str:
    """Stable key for a finding's subject.

    Cameras use Blue Iris's short name, which stays the same when the display name
    is changed. Other subjects (drives, services) use their lower-cased label.
    """
    if not subject:
        return ""
    if ctx.bi:
        for c in ctx.bi.cameras:
            if subject in (c.name, c.short_name):
                return f"camera:{c.short_name.lower()}"
    if subject in DEVICE_PROBES:
        return DEVICE_PROBES[subject]
    return f"item:{subject.strip().lower()}"


@dataclass
class RuleError:
    rule_id: str
    error: str


def run_rules(
    ctx: Context, only: Iterable[str] | None = None
) -> tuple[list[Finding], list[RuleError]]:
    # Importing the rule modules registers them.
    from bidoctor.rules import catalog  # noqa: F401

    wanted = set(only) if only else None
    findings: list[Finding] = []
    errors: list[RuleError] = []
    for r in REGISTRY.values():
        if wanted and r.rule_id not in wanted:
            continue
        try:
            found = list(r.func(ctx))
        except Exception as exc:  # one broken rule must not stop the scan
            errors.append(RuleError(r.rule_id, f"{type(exc).__name__}: {exc}"))
            continue
        for f in found:
            if not f.subject_key:
                f.subject_key = derive_subject_key(ctx, f.subject)
        findings.extend(found)
    findings.sort(key=lambda f: (-f.severity, f.category, f.rule_id, f.subject or ""))
    return findings, errors


def iter_rules() -> Iterator[Rule]:
    from bidoctor.rules import catalog  # noqa: F401

    yield from sorted(REGISTRY.values(), key=lambda r: r.rule_id)
