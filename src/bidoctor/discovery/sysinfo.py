"""Windows facts used by the system, storage and security rules.

Collected by a bundled read-only PowerShell script (sysinfo.ps1) that prints one
JSON object. Each section is independent; a section that fails contains
``{"error": "..."}`` instead of data.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from importlib import resources
from pathlib import Path
from typing import Any

from bidoctor.core import winpaths

SysInfo = dict[str, Any]


def _as_list(v: Any) -> list[Any]:
    """ConvertTo-Json turns one-element arrays into objects, and empty ones into null or,
    when a section produced no output at all, into ``{}`` (seen live)."""
    if v is None or v == {}:
        return []
    return [x for x in v if x != {}] if isinstance(v, list) else [v]


LIST_SECTIONS = (
    "hotfixes",
    "gpus",
    "physical_disks",
    "volumes",
    "firewall_rules",
    "firewall_profiles",
    "network_profiles",
    "listening",
    "adapters",
    "system_events",
)


def normalize(data: SysInfo) -> SysInfo:
    out = dict(data)
    for key in LIST_SECTIONS:
        if isinstance(out.get(key), dict) and "error" in out[key]:
            continue
        out[key] = _as_list(out.get(key))
    pf = out.get("pagefile")
    if isinstance(pf, dict) and "error" not in pf:
        pf = dict(pf)
        pf["files"] = _as_list(pf.get("files"))
        pf["settings"] = _as_list(pf.get("settings"))
        out["pagefile"] = pf
    d = out.get("defender")
    if isinstance(d, dict) and "error" not in d:
        out["defender"] = {k: [x for x in _as_list(v) if x] for k, v in d.items()}
    return out


def collect() -> SysInfo:
    if sys.platform != "win32":
        return {}
    env = {k: v for k, v in os.environ.items() if k.upper() != "PSMODULEPATH"}
    ref = resources.files("bidoctor.discovery").joinpath("sysinfo.ps1")
    with resources.as_file(ref) as script:
        p = subprocess.run(
            [
                winpaths.powershell(),
                "-NoProfile",
                "-NonInteractive",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                str(script),
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env,
            timeout=180,
        )
    text = p.stdout.strip().splitlines()
    for line in reversed(text):
        if line.startswith("{"):
            return normalize(json.loads(line))
    raise RuntimeError(f"system information script failed: {p.stderr.strip()[:300]}")


def load(path: Path) -> SysInfo:
    return normalize(json.loads(Path(path).read_text(encoding="utf-8-sig")))
