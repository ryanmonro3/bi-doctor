"""File version of a Windows executable (standard library only, via ctypes)."""

from __future__ import annotations

import ctypes
import sys
from pathlib import Path


def file_version(path: str | Path) -> str | None:
    """Return 'major.minor.build.revision' from the VS_FIXEDFILEINFO, or None."""
    if sys.platform != "win32":
        return None
    p = str(path)
    if not Path(p).is_file():
        return None
    version = ctypes.windll.version
    size = version.GetFileVersionInfoSizeW(p, None)
    if not size:
        return None
    buf = ctypes.create_string_buffer(size)
    if not version.GetFileVersionInfoW(p, 0, size, buf):
        return None
    ptr = ctypes.c_void_p()
    length = ctypes.c_uint()
    if not version.VerQueryValueW(buf, "\\", ctypes.byref(ptr), ctypes.byref(length)):
        return None
    words = ctypes.cast(ptr, ctypes.POINTER(ctypes.c_uint32 * 13)).contents
    # VS_FIXEDFILEINFO: signature, struct version, FileVersionMS, FileVersionLS, ...
    if words[0] != 0xFEEF04BD:
        return None
    ms, ls = words[2], words[3]
    return f"{ms >> 16}.{ms & 0xFFFF}.{ls >> 16}.{ls & 0xFFFF}"
