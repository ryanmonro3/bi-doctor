"""Rules engine: turns discovered facts into findings with evidence and a fix.

A rule is a function decorated with ``@rule(...)`` that receives a ``Context``
and yields ``Finding`` objects. Rules must tolerate missing data (for example
no event history, or no admin rights): they simply yield nothing.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Iterator
from dataclasses import asdict, dataclass, field
from datetime import UTC, date, datetime, tzinfo
from enum import IntEnum
from typing import Any

from bidoctor.analysis.logsummary import LogSummary
from bidoctor.core.config import Config
from bidoctor.core.probe import ProbeResult
from bidoctor.discovery.events import History
from bidoctor.discovery.model import BlueIris, Camera

DOCS_BASE = "https://github.com/ryanmonro3/bi-doctor/blob/main/docs/rules/"
ISSUE_BASE = "https://github.com/ryanmonro3/bi-doctor/issues/new?template=wrong-finding.yml"
RULE_ID_RE = re.compile(r"^[A-Z]{2,4}-\d{3}$")


def wrong_finding_url(rule_id: str) -> str:
    """The issue form for a finding that is wrong, with only the check ID in its title:
    nothing from the finding (a camera name, an address) goes into the link."""
    if not RULE_ID_RE.match(str(rule_id)):
        return ISSUE_BASE
    return f"{ISSUE_BASE}&title=Wrong+finding%3A+{rule_id}"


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
    # Muted in config.json: still reported, but listed apart and not counted.
    muted: bool = False
    muted_until: date | None = None
    mute_reason: str = ""
    # Which case of its check this is, for mutes moved from a retired check (a NET-005
    # mute covers only NET-001's "wired camera, a few losses a day"). Not in reports.
    scope: str = ""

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
        d.pop("scope")
        d["key"] = self.key
        d["severity"] = self.severity.label
        d["muted_until"] = self.muted_until.isoformat() if self.muted_until else None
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
    store: Any = None  # bidoctor.monitor.store.Store (read-only) when run by the monitor
    recordings: Any = None  # bidoctor.discovery.recordings.Recordings (folder listing)
    cache: dict[str, Any] = field(default_factory=dict)  # work shared by checks in one run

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

    def active_profile(self) -> tuple[int, bool]:
        """Blue Iris's active profile, and whether it is known (from the live API).

        Without the API, profile 1 is assumed: it is Blue Iris's default.
        """
        snap = self.api
        status = getattr(snap, "status", None) if snap is not None and snap.ok else None
        raw = status.get("profile") if isinstance(status, dict) else None
        try:
            n = int(raw)
        except TypeError, ValueError:
            return 1, False
        return (n, True) if 1 <= n <= 7 else (1, False)

    def threshold(self, rule_id: str, name: str) -> float:
        """A check's threshold: the user's value from config.json, else the default.

        Rules read every tunable number through here, so ``config.json`` can change
        it. Asking for a name the check did not declare is a programming error.
        """
        default = REGISTRY[rule_id].thresholds[name]
        setting = self.config.rules.get(rule_id)
        if setting and name in setting.thresholds:
            return setting.thresholds[name]
        return default


@dataclass(frozen=True)
class Rule:
    rule_id: str
    title: str
    category: str
    func: Callable[[Context], Iterable[Finding]]
    # Tunable numbers and their defaults, e.g. {"p95_ms": 300}. Users change them in
    # config.json ("rules" section); rules read them with ``ctx.threshold``.
    thresholds: dict[str, float] = field(default_factory=dict)


REGISTRY: dict[str, Rule] = {}


def rule(
    rule_id: str, title: str, category: str, thresholds: dict[str, float] | None = None
) -> Callable:
    def deco(func: Callable[[Context], Iterable[Finding]]) -> Callable:
        if rule_id in REGISTRY:
            raise ValueError(f"duplicate rule id {rule_id}")
        REGISTRY[rule_id] = Rule(rule_id, title, category, func, dict(thresholds or {}))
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
    rules_cfg = ctx.config.rules
    today = ctx.current_time().astimezone().date()
    findings: list[Finding] = []
    errors: list[RuleError] = []
    for r in REGISTRY.values():
        if wanted and r.rule_id not in wanted:
            continue
        setting = rules_cfg.get(r.rule_id)
        if setting and not setting.enabled and not wanted:
            continue  # turned off in config.json (an explicit ``only`` still runs it)
        try:
            found = list(r.func(ctx))
        except Exception as exc:  # one broken rule must not stop the scan
            errors.append(RuleError(r.rule_id, f"{type(exc).__name__}: {exc}"))
            continue
        for f in found:
            if not f.subject_key:
                f.subject_key = derive_subject_key(ctx, f.subject)
            _apply_mute(f, rules_cfg, today)
        findings.extend(found)
    findings.sort(key=lambda f: (f.muted, -f.severity, f.category, f.rule_id, f.subject or ""))
    return findings, errors


def _apply_mute(f: Finding, rules_cfg: dict, today: date) -> None:
    """Mark a finding muted by its own key, or by its check's ID. The finding's own
    entry wins, so one camera can be unmuted while the rest of the check stays muted."""
    for key in (f.key, f.rule_id):
        s = rules_cfg.get(key)
        if s is None or s.muted is None:
            continue
        moved = s.extra.get("moved_from")
        if moved and f.scope != moved:
            continue  # the retired check's mute covers only its own case
        if s.is_muted(today):
            f.muted, f.muted_until, f.mute_reason = True, s.muted_until, s.reason
            return
        if s.muted is False:
            return  # explicitly not muted, even if the whole check is
        # A mute that has ended: fall through to the check's own entry.


def iter_rules() -> Iterator[Rule]:
    from bidoctor.rules import catalog  # noqa: F401

    yield from sorted(REGISTRY.values(), key=lambda r: r.rule_id)
