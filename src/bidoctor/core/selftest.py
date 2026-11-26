"""Installation self-test: is bi-doctor installed and protected correctly?"""

from __future__ import annotations

import ctypes
import json
import os
import platform
import subprocess
import sys
import tempfile
from collections.abc import Callable
from dataclasses import asdict, dataclass
from pathlib import Path

from bidoctor.build import describe
from bidoctor.core import winpaths
from bidoctor.core.paths import Paths

SID_SYSTEM = "S-1-5-18"
SID_ADMINS = "S-1-5-32-544"
ALLOWED_SIDS = {SID_SYSTEM, SID_ADMINS}

OK, WARN, FAIL = "ok", "warn", "fail"


@dataclass(frozen=True)
class Check:
    name: str
    status: str
    detail: str

    def to_dict(self) -> dict[str, str]:
        return asdict(self)


@dataclass(frozen=True)
class AclInfo:
    """Simplified view of a folder's permissions."""

    protected: bool  # inheritance from the parent folder is disabled
    allow_sids: frozenset[str]
    deny_sids: frozenset[str]


AclReader = Callable[[Path], AclInfo]

_ACL_SCRIPT = (
    "$a = Get-Acl -LiteralPath $env:BIDOCTOR_ACL_PATH; "
    "$r = @($a.Access | ForEach-Object { @{ sid = "
    "$_.IdentityReference.Translate([Security.Principal.SecurityIdentifier]).Value; "
    "type = $_.AccessControlType.ToString() } }); "
    "@{ protected = $a.AreAccessRulesProtected; rules = $r } | ConvertTo-Json -Compress -Depth 4"
)


def read_acl_windows(path: Path) -> AclInfo:
    """Read a folder's ACL via PowerShell (SIDs, so it works in any Windows language)."""
    # Drop PSModulePath: when started from PowerShell 7, Windows PowerShell 5.1 would
    # otherwise load PowerShell 7's modules and return incomplete ACLs.
    env = {k: v for k, v in os.environ.items() if k.upper() != "PSMODULEPATH"}
    env["BIDOCTOR_ACL_PATH"] = str(path)
    out = subprocess.run(
        [winpaths.powershell(), "-NoProfile", "-NonInteractive", "-Command", _ACL_SCRIPT],
        capture_output=True,
        text=True,
        check=True,
        env=env,
        timeout=60,
    ).stdout
    return parse_acl_json(out)


def parse_acl_json(text: str) -> AclInfo:
    data = json.loads(text)
    rules = data.get("rules") or []
    if isinstance(rules, dict):  # ConvertTo-Json collapses single-item arrays
        rules = [rules]
    allow = frozenset(r["sid"] for r in rules if r.get("type") == "Allow")
    deny = frozenset(r["sid"] for r in rules if r.get("type") == "Deny")
    return AclInfo(protected=bool(data.get("protected")), allow_sids=allow, deny_sids=deny)


def acl_problems(info: AclInfo) -> list[str]:
    problems = []
    if not info.protected:
        problems.append("inherits permissions from its parent folder")
    extra = sorted(info.allow_sids - ALLOWED_SIDS)
    if extra:
        problems.append("also grants access to " + ", ".join(extra))
    missing = sorted(ALLOWED_SIDS - info.allow_sids)
    if missing:
        problems.append("does not grant access to " + ", ".join(missing))
    return problems


def is_admin() -> bool:
    if sys.platform != "win32":
        return False
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except (AttributeError, OSError):
        return False


def _writable(folder: Path) -> tuple[bool, str]:
    try:
        with tempfile.NamedTemporaryFile(dir=folder, prefix=".selftest-", delete=True):
            pass
    except OSError as exc:
        return False, exc.strerror or str(exc)
    return True, "writable"


def run_selftest(
    paths: Paths | None = None,
    acl_reader: AclReader | None = None,
    admin: bool | None = None,
) -> list[Check]:
    paths = paths or Paths.default()
    admin = is_admin() if admin is None else admin
    if acl_reader is None and sys.platform == "win32":
        acl_reader = read_acl_windows

    checks = [
        Check("bi-doctor", OK, describe()),
        Check(
            "platform",
            OK if sys.platform == "win32" else FAIL,
            f"{platform.system()} {platform.release()}",
        ),
        Check(
            "python",
            OK if sys.version_info >= (3, 12) else FAIL,
            platform.python_version(),
        ),
        Check(
            "elevated",
            OK if admin else WARN,
            "running as administrator" if admin else "not elevated: some checks may fail",
        ),
    ]

    if not paths.root.is_dir():
        checks.append(Check("data folder", FAIL, f"{paths.root} does not exist; run install.ps1"))
        return checks

    for name, folder in paths.subdirs().items():
        if not folder.is_dir():
            checks.append(Check(f"{name} folder", FAIL, f"{folder} is missing"))
            continue
        if admin:
            ok, detail = _writable(folder)
            checks.append(Check(f"{name} folder", OK if ok else FAIL, f"{folder}: {detail}"))
        else:
            checks.append(Check(f"{name} folder", OK, str(folder)))

    if acl_reader is not None:
        try:
            problems = acl_problems(acl_reader(paths.root))
        except (OSError, subprocess.SubprocessError, ValueError, KeyError) as exc:
            checks.append(Check("permissions", WARN, f"could not read permissions: {exc}"))
        else:
            if problems:
                checks.append(Check("permissions", FAIL, f"{paths.root} " + "; ".join(problems)))
            else:
                checks.append(Check("permissions", OK, "SYSTEM and Administrators only"))
    return checks


def overall(checks: list[Check]) -> str:
    statuses = {c.status for c in checks}
    if FAIL in statuses:
        return FAIL
    return WARN if WARN in statuses else OK
