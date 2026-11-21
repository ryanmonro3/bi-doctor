"""Read the Blue Iris registry tree.

The tree is represented as nested dictionaries::

    {"values": {"name": value, ...}, "keys": {"Subkey": {...}, ...}}

Binary values are reduced to ``{"$binary": <length>}``; credential-like values
are never read (see redact.py) and the licence and web-server user keys are
skipped. The same format is used for test fixtures, so discovery code never
touches ``winreg`` directly.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

from bidoctor.discovery.redact import is_secret_name, is_skipped_key

BI_KEY = r"SOFTWARE\Perspective Software\Blue Iris"
BI_KEY_WOW64 = r"SOFTWARE\WOW6432Node\Perspective Software\Blue Iris"

Tree = dict[str, Any]


class RegistryNotFound(LookupError):
    """Blue Iris is not installed (or its registry key cannot be read)."""


def empty_tree() -> Tree:
    return {"values": {}, "keys": {}}


def read_windows_registry(key_path: str | None = None) -> Tree:
    """Read the Blue Iris tree from HKLM (64-bit view, then the 32-bit view)."""
    if sys.platform != "win32":
        raise RegistryNotFound("the Windows registry is only available on Windows")
    import winreg

    candidates = [key_path] if key_path else [BI_KEY, BI_KEY_WOW64]
    for path in candidates:
        try:
            handle = winreg.OpenKey(
                winreg.HKEY_LOCAL_MACHINE, path, 0, winreg.KEY_READ | winreg.KEY_WOW64_64KEY
            )
        except OSError:
            continue
        with handle:
            return _read_key(winreg, handle)
    raise RegistryNotFound(f"HKLM\\{candidates[0]} not found")


def _read_key(winreg: Any, handle: Any) -> Tree:
    tree = empty_tree()
    index = 0
    while True:
        try:
            name, value, kind = winreg.EnumValue(handle, index)
        except OSError:
            break
        index += 1
        if is_secret_name(name):
            continue
        if kind == winreg.REG_BINARY:
            value = {"$binary": len(value or b"")}
        elif kind == winreg.REG_QWORD and isinstance(value, bytes):
            value = int.from_bytes(value, "little")
        tree["values"][name] = value
    index = 0
    while True:
        try:
            sub = winreg.EnumKey(handle, index)
        except OSError:
            break
        index += 1
        if is_skipped_key(sub):
            continue
        try:
            with winreg.OpenKey(handle, sub) as child:
                tree["keys"][sub] = _read_key(winreg, child)
        except OSError:
            continue
    return tree


def load_tree(path: Path) -> Tree:
    """Load a tree saved as JSON (fixtures, captures)."""
    data = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    return normalize_tree(data)


def normalize_tree(data: Any) -> Tree:
    """Accept trees produced by capture_bi.ps1 (PowerShell JSON quirks included)."""
    tree = empty_tree()
    if not isinstance(data, dict):
        return tree
    for name, value in (data.get("values") or {}).items():
        if is_secret_name(name):
            continue
        tree["values"][name] = value
    for name, child in (data.get("keys") or {}).items():
        if not is_skipped_key(name):
            tree["keys"][name] = normalize_tree(child)
    return tree


def subtree(tree: Tree, *path: str) -> Tree:
    """Return a nested key (case-insensitive), or an empty tree."""
    node = tree
    for part in path:
        keys = node.get("keys", {})
        match = next((k for k in keys if k.lower() == part.lower()), None)
        if match is None:
            return empty_tree()
        node = keys[match]
    return node


def value(tree: Tree, name: str, default: Any = None) -> Any:
    values = tree.get("values", {})
    if name in values:
        return values[name]
    lower = name.lower()
    for key, v in values.items():
        if key.lower() == lower:
            return v
    return default
