"""The single redaction layer for everything bi-doctor reads from Blue Iris.

Credential-like settings (passwords, tokens, keys) are never kept in clear text:
discovery replaces them with a short salted fingerprint, so a change can still be
detected without storing or printing the value. Keep the name pattern in sync
with tools/fixtures/capture_bi.ps1.
"""

from __future__ import annotations

import hashlib
import hmac
import re
from typing import Any

_SECRET_NAME = re.compile(r"pass|pwd|(^|_)pw|pw$|secret|token|auth(?!enticate)|_api$|key", re.I)
# Names that match the pattern but are known to be harmless.
_NOT_SECRET = frozenset({"accel_key", "keyrate", "wm_keyframes", "keyframes"})
# Registry keys that are skipped entirely (licence and web-server user accounts).
SKIP_KEYS = frozenset({"registration", "users"})

REDACTED = "<redacted>"


def is_secret_name(name: str) -> bool:
    lower = name.lower()
    return lower not in _NOT_SECRET and bool(_SECRET_NAME.search(lower))


def is_skipped_key(name: str) -> bool:
    return name.lower() in SKIP_KEYS


def fingerprint(value: Any, salt: bytes) -> str:
    """Short keyed hash of a secret. Only meaningful together with the local salt."""
    data = repr(value).encode("utf-8")
    return "fp:" + hmac.new(salt, data, hashlib.sha256).hexdigest()[:12]


def redact_values(values: dict[str, Any], salt: bytes | None = None) -> dict[str, Any]:
    """Return a copy of a registry value map with secrets replaced."""
    out: dict[str, Any] = {}
    for name, value in values.items():
        if is_secret_name(name):
            out[name] = fingerprint(value, salt) if salt else REDACTED
        else:
            out[name] = value
    return out
