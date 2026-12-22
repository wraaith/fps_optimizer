"""
AI System Performance Booster — Safe Actions Layer
Never kills processes. Only clears caches or adjusts background priorities safely.
"""
import ctypes
import ctypes.wintypes as wintypes
import logging
import os
import subprocess
import psutil

log = logging.getLogger("ai_perf_booster.actions")

_EMPTY_STANDBY_EXE = os.path.join(os.path.dirname(__file__), "EmptyStandbyList.exe")


def _get_protected_names() -> set:
    try:
        from sentinel.game_detection_config import SYSTEM_PROCESSES
        return set(SYSTEM_PROCESSES) | {"python.exe", "pythonw.exe", "fps_optimizer.exe"}
    except Exception:
        return {"system", "system idle process", "csrss.exe", "wininit.exe", "lsass.exe",
                "services.exe", "smss.exe", "winlogon.exe", "dwm.exe", "explorer.exe",
                "python.exe", "pythonw.exe", "fps_optimizer.exe"}


def clear_standby_memory():
    """Flush Windows standby memory via native API, with EmptyStandbyList.exe fallback."""
    try:
        from optimize.optimizer_service import clear_standby_memory as opt_clear
        res = opt_clear()
        if isinstance(res, dict) and res.get("success"):
            return True
    except Exception as e:
        log.debug("Native standby clear failed: %s", e)

    if os.path.isfile(_EMPTY_STANDBY_EXE):
        try:
            subprocess.run(
                [_EMPTY_STANDBY_EXE, "standbylist"],
                check=True,
                timeout=10,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            return True
        except Exception as e:
            log.warning("EmptyStandbyList fallback failed: %s", e)
            return False
    return False


def lower_background_priority(exclude_names=None, exclude_pids=None, mem_threshold_mb=100):
    """Safely lower priority of heavy background apps, protecting OS, anti-cheat, and self."""
    exclude_set = _get_protected_names() | {n.lower() for n in (exclude_names or [])}
    protected_pids = {0, 4, os.getpid()} | set(exclude_pids or [])
    lowered = []

    idle_cls = getattr(psutil, "IDLE_PRIORITY_CLASS", None)
    below_normal = getattr(psutil, "BELOW_NORMAL_PRIORITY_CLASS", None)
    if below_normal is None:
        return lowered

    for p in psutil.process_iter(["pid", "name", "memory_info"]):
        try:
            pid = p.info["pid"]
            name = (p.info["name"] or "").lower()
            mem_info = p.info["memory_info"]
            if pid in protected_pids or pid <= 4 or name in exclude_set or mem_info is None:
                continue
            mem_mb = mem_info.rss / (1024 * 1024)
            if mem_mb < mem_threshold_mb:
                continue
            if idle_cls is not None and p.nice() == idle_cls:
                continue
            p.nice(below_normal)
            lowered.append(p.info["name"])
        except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
            continue
    return lowered


def review_pagefile_size():
    """Advisory only: pagefile resize requires admin restart and user confirmation."""
    log.info("Advisory: Pagefile is under pressure; consider increasing it in Windows settings.")
    return "advisory_logged"


def trim_all_working_sets(exclude_pids=None):
    """Safely trim working sets of non-protected processes using typed 64-bit Win32 APIs."""
    try:
        from optimize.optimizer_service import trim_all_working_sets as opt_trim
        res = opt_trim(exclude_pids=exclude_pids)
        if isinstance(res, dict) and res.get("trimmed", 0) > 0:
            return [f"trimmed:{res['trimmed']}"]
    except Exception as e:
        log.debug("Native trim_all_working_sets fallback: %s", e)

    if os.name != "nt":
        return []

    protected_names = _get_protected_names()
    protected_pids = {0, 4, os.getpid()} | set(exclude_pids or [])
    trimmed = []

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.SetProcessWorkingSetSize.argtypes = [wintypes.HANDLE, ctypes.c_size_t, ctypes.c_size_t]
    kernel32.SetProcessWorkingSetSize.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL

    PROCESS_SET_QUOTA = 0x0100
    PROCESS_QUERY_INFORMATION = 0x0400
    NEG_ONE = ctypes.c_size_t(-1)

    for p in psutil.process_iter(["pid", "name"]):
        try:
            pid = p.info["pid"]
            name = (p.info["name"] or "").lower()
            if pid in protected_pids or pid <= 4 or name in protected_names:
                continue
            handle = kernel32.OpenProcess(PROCESS_SET_QUOTA | PROCESS_QUERY_INFORMATION, False, pid)
            if not handle:
                continue
            try:
                if kernel32.SetProcessWorkingSetSize(handle, NEG_ONE, NEG_ONE):
                    trimmed.append(pid)
            finally:
                kernel32.CloseHandle(handle)
        except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
            continue
    return trimmed


trim_working_sets_safe = trim_all_working_sets

ACTION_MAP = {
    "CLEAR_STANDBY_MEMORY": clear_standby_memory,
    "LOWER_BACKGROUND_PROCESS_PRIORITY": lower_background_priority,
    "REVIEW_PAGEFILE_SIZE": review_pagefile_size,
    "TRIM_ALL_WORKING_SETS": trim_all_working_sets,
}


def execute(actions):
    results = {}
    for a in actions:
        fn = ACTION_MAP.get(a)
        if fn:
            results[a] = fn()
    return results
