"""Available-memory guard so long crawls stop gracefully instead of exhausting the machine."""
from __future__ import annotations

import ctypes
import os
import sys


def available_memory_mb() -> int | None:
    """Free physical memory in MB, or None if it cannot be determined."""
    try:
        import psutil  # type: ignore

        return int(psutil.virtual_memory().available / 1048576)
    except Exception:
        pass
    if sys.platform == "win32":
        class MEMORYSTATUSEX(ctypes.Structure):
            _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                        ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                        ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                        ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                        ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]

        st = MEMORYSTATUSEX()
        st.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(st)):
            return int(st.ullAvailPhys / 1048576)
        return None
    try:
        with open("/proc/meminfo") as fh:
            for line in fh:
                if line.startswith("MemAvailable:"):
                    return int(line.split()[1]) // 1024
    except OSError:
        pass
    if hasattr(os, "sysconf"):
        try:
            return int(os.sysconf("SC_AVPHYS_PAGES") * os.sysconf("SC_PAGE_SIZE") / 1048576)
        except (ValueError, OSError):
            return None
    return None


def total_memory_mb() -> int | None:
    """Installed physical memory in MB (Windows / Linux), or None."""
    if sys.platform == "win32":
        class MEMORYSTATUSEX(ctypes.Structure):
            _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                        ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                        ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                        ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                        ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
        st = MEMORYSTATUSEX()
        st.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(st)):
            return int(st.ullTotalPhys / 1048576)
        return None
    try:
        with open("/proc/meminfo") as fh:
            for line in fh:
                if line.startswith("MemTotal:"):
                    return int(line.split()[1]) // 1024
    except OSError:
        pass
    return None


class MemoryGuard:
    """Trips once free memory drops below the threshold; stays tripped for the rest of the batch."""

    def __init__(self, min_free_mb: int, probe=available_memory_mb):
        self.min_free_mb = min_free_mb
        self._probe = probe
        self.tripped_reason: str | None = None

    def ok(self) -> bool:
        if self.tripped_reason:
            return False
        free = self._probe()
        if free is not None and free < self.min_free_mb:
            self.tripped_reason = (f"stopped gracefully: available memory {free} MB below "
                                   f"MIN_FREE_MEMORY_MB={self.min_free_mb}")
        return self.tripped_reason is None
