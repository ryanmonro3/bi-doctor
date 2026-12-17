"""Windows performance data through ctypes (standard library only).

* The service's process ID, from the Service Control Manager.
* A process's CPU time, private memory and handle count.
* GPU engine use and GPU memory per process, from the PDH counters
  ``\\GPU Engine(*)\\Utilization Percentage`` and ``\\GPU Process Memory(*)\\...``.
  Instance names look like ``pid_8492_luid_..._engtype_VideoDecode``.
"""

from __future__ import annotations

import ctypes
import sys
from ctypes import wintypes

SC_MANAGER_CONNECT = 0x0001
SERVICE_QUERY_STATUS = 0x0004
SC_STATUS_PROCESS_INFO = 0
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
PDH_FMT_DOUBLE = 0x00000200
PDH_FMT_NOCAP100 = 0x00008000
PDH_MORE_DATA = 0x800007D2
PDH_CSTATUS_VALID = (0, 1)  # valid data, new data

GPU_ENGINE = r"\GPU Engine(*)\Utilization Percentage"
GPU_DEDICATED = r"\GPU Process Memory(*)\Dedicated Usage"
GPU_SHARED = r"\GPU Process Memory(*)\Shared Usage"


class _ServiceStatusProcess(ctypes.Structure):
    _fields_ = [(n, wintypes.DWORD) for n in (
        "dwServiceType", "dwCurrentState", "dwControlsAccepted", "dwWin32ExitCode",
        "dwServiceSpecificExitCode", "dwCheckPoint", "dwWaitHint", "dwProcessId", "dwServiceFlags",
    )]  # fmt: skip


class _MemoryCounters(ctypes.Structure):  # PROCESS_MEMORY_COUNTERS_EX
    _fields_ = [
        ("cb", wintypes.DWORD),
        ("PageFaultCount", wintypes.DWORD),
        *[(n, ctypes.c_size_t) for n in (
            "PeakWorkingSetSize", "WorkingSetSize", "QuotaPeakPagedPoolUsage",
            "QuotaPagedPoolUsage", "QuotaPeakNonPagedPoolUsage", "QuotaNonPagedPoolUsage",
            "PagefileUsage", "PeakPagefileUsage", "PrivateUsage",
        )],
    ]  # fmt: skip


class _MemoryStatusEx(ctypes.Structure):  # MEMORYSTATUSEX
    _fields_ = [
        ("dwLength", wintypes.DWORD),
        ("dwMemoryLoad", wintypes.DWORD),
        *[(n, ctypes.c_uint64) for n in (
            "ullTotalPhys", "ullAvailPhys", "ullTotalPageFile", "ullAvailPageFile",
            "ullTotalVirtual", "ullAvailVirtual", "ullAvailExtendedVirtual",
        )],
    ]  # fmt: skip


class _PdhValue(ctypes.Structure):  # PDH_FMT_COUNTERVALUE with the double member
    _fields_ = [("CStatus", wintypes.DWORD), ("doubleValue", ctypes.c_double)]


class _PdhItem(ctypes.Structure):  # PDH_FMT_COUNTERVALUE_ITEM_W
    _fields_ = [("szName", ctypes.c_wchar_p), ("FmtValue", _PdhValue)]


def _filetime(ft: wintypes.FILETIME) -> float:
    return ((ft.dwHighDateTime << 32) | ft.dwLowDateTime) / 1e7


class WindowsPerf:
    """The real data sources. Every method returns None (or {}) rather than raising when
    something is not available, except where noted."""

    def __init__(self) -> None:
        if sys.platform != "win32":
            raise OSError("WindowsPerf requires Windows")
        self.k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self.adv = ctypes.WinDLL("advapi32", use_last_error=True)
        self.pdh = ctypes.WinDLL("pdh")
        # 64-bit handles: every function needs its argument types declared.
        H, D, P = wintypes.HANDLE, wintypes.DWORD, ctypes.c_void_p
        self.adv.OpenSCManagerW.restype = H
        self.adv.OpenSCManagerW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR, D]
        self.adv.OpenServiceW.restype = H
        self.adv.OpenServiceW.argtypes = [H, wintypes.LPCWSTR, D]
        self.adv.QueryServiceStatusEx.argtypes = [H, ctypes.c_int, P, D, ctypes.POINTER(D)]
        self.adv.CloseServiceHandle.argtypes = [H]
        self.k32.OpenProcess.restype = H
        self.k32.OpenProcess.argtypes = [D, wintypes.BOOL, D]
        self.k32.GetProcessTimes.argtypes = [H] + [ctypes.POINTER(wintypes.FILETIME)] * 4
        self.k32.K32GetProcessMemoryInfo.argtypes = [H, P, D]
        self.k32.GetProcessHandleCount.argtypes = [H, ctypes.POINTER(D)]
        self.k32.CloseHandle.argtypes = [H]
        self.k32.GetTickCount64.restype = ctypes.c_uint64
        self.k32.GlobalMemoryStatusEx.argtypes = [ctypes.POINTER(_MemoryStatusEx)]
        self.k32.GlobalMemoryStatusEx.restype = wintypes.BOOL
        self.pdh.PdhOpenQueryW.argtypes = [wintypes.LPCWSTR, ctypes.c_size_t, ctypes.POINTER(P)]
        self.pdh.PdhAddEnglishCounterW.argtypes = [
            P,
            wintypes.LPCWSTR,
            ctypes.c_size_t,
            ctypes.POINTER(P),
        ]
        self.pdh.PdhCollectQueryData.argtypes = [P]
        self.pdh.PdhGetFormattedCounterArrayW.argtypes = [
            P,
            D,
            ctypes.POINTER(D),
            ctypes.POINTER(D),
            P,
        ]
        self.pdh.PdhCloseQuery.argtypes = [P]
        for f in ("PdhOpenQueryW", "PdhAddEnglishCounterW", "PdhCollectQueryData",
                  "PdhGetFormattedCounterArrayW", "PdhCloseQuery"):  # fmt: skip
            getattr(self.pdh, f).restype = D  # PDH status codes are unsigned
        self._query = None
        self._counters: dict[str, ctypes.c_void_p] = {}
        self.gpu_error: str | None = None
        self._open_gpu()

    # --- the whole PC ---------------------------------------------------------------

    def system_memory(self) -> tuple[float, int, int, int, int] | None:
        """(RAM in use %, RAM total, RAM available, commit limit, commit available) in bytes.

        The commit limit is RAM plus the page file; committed memory is what programs
        have reserved. Windows grows a system-managed page file when commit nears the limit.
        """
        m = _MemoryStatusEx()
        m.dwLength = ctypes.sizeof(_MemoryStatusEx)
        if not self.k32.GlobalMemoryStatusEx(ctypes.byref(m)):
            return None
        return (
            float(m.dwMemoryLoad),
            m.ullTotalPhys,
            m.ullAvailPhys,
            m.ullTotalPageFile,
            m.ullAvailPageFile,
        )

    def system_uptime(self) -> float | None:
        """Seconds since Windows started, as Task Manager shows it. With Fast Startup (the
        default on Windows 10 and 11) "Shut down" does not start it again: only Restart does."""
        return self.k32.GetTickCount64() / 1000.0

    # --- service and process ------------------------------------------------------

    def service_pid(self, name: str) -> int | None:
        scm = self.adv.OpenSCManagerW(None, None, SC_MANAGER_CONNECT)
        if not scm:
            return None
        try:
            svc = self.adv.OpenServiceW(scm, name, SERVICE_QUERY_STATUS)
            if not svc:
                return None
            try:
                st = _ServiceStatusProcess()
                needed = wintypes.DWORD()
                ok = self.adv.QueryServiceStatusEx(
                    svc,
                    SC_STATUS_PROCESS_INFO,
                    ctypes.byref(st),
                    ctypes.sizeof(st),
                    ctypes.byref(needed),
                )
                return int(st.dwProcessId) if ok and st.dwProcessId else None
            finally:
                self.adv.CloseServiceHandle(svc)
        finally:
            self.adv.CloseServiceHandle(scm)

    def process(self, pid: int) -> tuple[float, float, int] | None:
        """(CPU seconds used, private memory in bytes, handle count), or None."""
        # Limited query rights are enough for times, memory counters and handle count.
        h = self.k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not h:
            return None
        try:
            c, e, k, u = (wintypes.FILETIME() for _ in range(4))
            if not self.k32.GetProcessTimes(h, *(ctypes.byref(x) for x in (c, e, k, u))):
                return None
            mem = _MemoryCounters()
            mem.cb = ctypes.sizeof(mem)
            private = (
                float(mem.PrivateUsage)
                if self.k32.K32GetProcessMemoryInfo(h, ctypes.byref(mem), mem.cb)
                else -1.0
            )
            handles = wintypes.DWORD()
            count = (
                int(handles.value)
                if self.k32.GetProcessHandleCount(h, ctypes.byref(handles))
                else -1
            )
            return _filetime(k) + _filetime(u), private, count
        finally:
            self.k32.CloseHandle(h)

    # --- GPU counters ---------------------------------------------------------------

    def _open_gpu(self) -> None:
        q = ctypes.c_void_p()
        if self.pdh.PdhOpenQueryW(None, 0, ctypes.byref(q)) != 0:
            self.gpu_error = "could not open a performance counter query"
            return
        self._query = q
        for path in (GPU_ENGINE, GPU_DEDICATED, GPU_SHARED):
            h = ctypes.c_void_p()
            status = self.pdh.PdhAddEnglishCounterW(q, path, 0, ctypes.byref(h))
            if status == 0:
                self._counters[path] = h
        if GPU_ENGINE not in self._counters:
            self.gpu_error = "GPU counters are not available on this PC"
        self.pdh.PdhCollectQueryData(q)  # engine use is a rate: needs a first sample

    def _array(self, path: str) -> dict[str, float]:
        h = self._counters.get(path)
        if h is None:
            return {}
        size, count = wintypes.DWORD(0), wintypes.DWORD(0)
        fmt = PDH_FMT_DOUBLE | PDH_FMT_NOCAP100
        status = self.pdh.PdhGetFormattedCounterArrayW(
            h, fmt, ctypes.byref(size), ctypes.byref(count), None
        )
        if status & 0xFFFFFFFF != PDH_MORE_DATA or not size.value:
            return {}
        buf = (ctypes.c_byte * size.value)()
        status = self.pdh.PdhGetFormattedCounterArrayW(
            h, fmt, ctypes.byref(size), ctypes.byref(count), buf
        )
        if status != 0:
            return {}
        items = ctypes.cast(buf, ctypes.POINTER(_PdhItem))
        return {
            items[i].szName: items[i].FmtValue.doubleValue
            for i in range(count.value)
            if items[i].FmtValue.CStatus in PDH_CSTATUS_VALID and items[i].szName
        }

    def gpu(self) -> tuple[dict[str, float], dict[str, float]]:
        """({engine instance: use %}, {memory instance: dedicated + shared bytes})."""
        if self._query is None or not self._counters:
            return {}, {}
        if self.pdh.PdhCollectQueryData(self._query) != 0:
            return {}, {}
        memory: dict[str, float] = {}
        for path in (GPU_DEDICATED, GPU_SHARED):
            for name, v in self._array(path).items():
                memory[name] = memory.get(name, 0.0) + v
        return self._array(GPU_ENGINE), memory

    def close(self) -> None:
        if self._query is not None:
            self.pdh.PdhCloseQuery(self._query)
            self._query = None
