"""Blue Iris API credentials, encrypted with Windows DPAPI.

The password is encrypted with machine scope (``CRYPTPROTECT_LOCAL_MACHINE``) so
the monitor can read it when it runs as SYSTEM. Machine scope means any process
on this PC could decrypt the blob, so the file lives in the ``secret`` folder,
which the installer restricts to SYSTEM and Administrators. Use a limited Blue
Iris user (not an administrator) so the stored password can only view cameras.

The password is never printed, logged or written anywhere else.
"""

from __future__ import annotations

import ctypes
import json
import os
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

from bidoctor.core.paths import Paths

FILE_NAME = "bi-credentials.bin"
_ENTROPY = b"bi-doctor:blue-iris-api:v1"
CRYPTPROTECT_UI_FORBIDDEN = 0x1
CRYPTPROTECT_LOCAL_MACHINE = 0x4


class SecretError(Exception):
    pass


@dataclass(frozen=True)
class Credentials:
    username: str
    password: str

    def __repr__(self) -> str:  # never show the password in tracebacks or logs
        return f"Credentials(username={self.username!r}, password=<hidden>)"

    __str__ = __repr__


class _Blob(ctypes.Structure):
    _fields_ = [("cbData", ctypes.c_uint32), ("pbData", ctypes.POINTER(ctypes.c_ubyte))]


def _blob(data: bytes) -> tuple[_Blob, ctypes.Array]:
    buf = (ctypes.c_ubyte * len(data)).from_buffer_copy(data)
    return _Blob(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_ubyte))), buf


def _crypt(data: bytes, protect: bool) -> bytes:
    if sys.platform != "win32":
        raise SecretError("Saving the password needs Windows (DPAPI).")
    crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32")
    src, _keep1 = _blob(data)
    ent, _keep2 = _blob(_ENTROPY)
    out = _Blob()
    flags = CRYPTPROTECT_UI_FORBIDDEN | (CRYPTPROTECT_LOCAL_MACHINE if protect else 0)
    if protect:
        ok = crypt32.CryptProtectData(
            ctypes.byref(src), "bi-doctor", ctypes.byref(ent), None, None, flags, ctypes.byref(out)
        )
    else:
        ok = crypt32.CryptUnprotectData(
            ctypes.byref(src), None, ctypes.byref(ent), None, None, flags, ctypes.byref(out)
        )
    if not ok:
        raise SecretError(
            f"Windows could not {'encrypt' if protect else 'decrypt'} the password "
            f"(error {ctypes.get_last_error()})."
        )
    try:
        return ctypes.string_at(out.pbData, out.cbData)
    finally:
        kernel32.LocalFree(out.pbData)


def secret_path(paths: Paths | None = None) -> Path:
    return (paths or Paths.default()).secret / FILE_NAME


def save(creds: Credentials, paths: Paths | None = None) -> Path:
    if not creds.username or not creds.password:
        raise SecretError("User name and password are both required.")
    payload = json.dumps({"username": creds.username, "password": creds.password}).encode()
    blob = _crypt(payload, protect=True)
    path = secret_path(paths)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".cred-", suffix=".bin")
    with os.fdopen(fd, "wb") as f:
        f.write(blob)
    os.replace(tmp, path)
    return path


def load(paths: Paths | None = None) -> Credentials | None:
    path = secret_path(paths)
    if not path.is_file():
        return None
    try:
        data = json.loads(_crypt(path.read_bytes(), protect=False))
        return Credentials(str(data["username"]), str(data["password"]))
    except (ValueError, KeyError, TypeError) as exc:
        raise SecretError(
            f"The saved credentials are damaged; run 'bidoctor set-credentials' "
            f"again ({type(exc).__name__})."
        ) from None


def delete(paths: Paths | None = None) -> bool:
    path = secret_path(paths)
    if path.is_file():
        path.unlink()
        return True
    return False
