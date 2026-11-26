"""Full paths of the Windows programs bi-doctor starts.

Starting "powershell.exe" by name makes Windows search the current folder and PATH
before System32. bi-doctor runs elevated or as SYSTEM, so it names the program in the
Windows folder instead.
"""

from __future__ import annotations

import os
from pathlib import Path


def windows_dir() -> Path:
    return Path(os.environ.get("SYSTEMROOT") or os.environ.get("WINDIR") or r"C:\Windows")


def system32(name: str) -> str:
    """For example system32("wevtutil.exe") -> C:\\Windows\\System32\\wevtutil.exe."""
    return str(windows_dir() / "System32" / name)


def powershell() -> str:
    return str(windows_dir() / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe")


def explorer() -> str:
    return str(windows_dir() / "explorer.exe")
