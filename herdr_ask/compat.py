"""The few things that differ between Windows and Unix."""
from __future__ import annotations

import os
import sys
import time

WINDOWS = os.name == "nt"

if WINDOWS:
    import msvcrt
else:
    import fcntl


def lock(f) -> None:
    """Exclusive lock on an open file, waiting as long as it takes."""
    if not WINDOWS:
        fcntl.flock(f, fcntl.LOCK_EX)
        return
    while True:
        f.seek(0)
        try:
            # Locks one byte at offset 0; LK_LOCK itself retries for ~10 s.
            msvcrt.locking(f.fileno(), msvcrt.LK_LOCK, 1)
            return
        except OSError:
            time.sleep(0.05)


def unlock(f) -> None:
    if not WINDOWS:
        fcntl.flock(f, fcntl.LOCK_UN)
        return
    f.seek(0)
    msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)


def replace(src: str, dst: str, attempts: int = 100) -> None:
    """os.replace, retrying while a reader on Windows has dst open."""
    for i in range(attempts):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if not WINDOWS or i == attempts - 1:
                raise
            time.sleep(0.02)


def pid_alive(pid: int) -> bool:
    if not WINDOWS:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        except PermissionError:
            return True
        return True
    # os.kill on Windows would terminate the process, so ask the kernel instead.
    import ctypes
    from ctypes import wintypes
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenProcess.restype = wintypes.HANDLE
    PROCESS_QUERY_LIMITED_INFORMATION, STILL_ACTIVE = 0x1000, 259
    handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return ctypes.get_last_error() == 5  # access denied: it exists
    try:
        code = wintypes.DWORD()
        if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
            return True
        return code.value == STILL_ACTIVE
    finally:
        kernel32.CloseHandle(handle)


def command(path: str) -> list[str]:
    """argv prefix that runs `path`; a .py file (the test fakes) runs with this Python."""
    if path.endswith(".py"):
        return [sys.executable, path]
    return [path]


def utf8_stdio() -> None:
    """JSON and answers go through pipes as UTF-8, whatever the Windows code page."""
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        try:
            if stream and not stream.isatty():
                stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError, OSError):
            pass


def in_wsl() -> bool:
    """Linux running under Windows' WSL (where the desktop app may be the Windows one)."""
    if WINDOWS or not sys.platform.startswith("linux"):
        return False
    if os.environ.get("WSL_DISTRO_NAME"):
        return True
    try:
        with open("/proc/sys/kernel/osrelease", encoding="utf-8") as f:
            return "microsoft" in f.read().lower()
    except OSError:
        return False


def windows_home_from_wsl() -> str | None:
    """The Windows user's home folder as a WSL path (/mnt/c/Users/me), if it can be found."""
    import subprocess
    try:
        win = subprocess.run(["cmd.exe", "/c", "echo %USERPROFILE%"], capture_output=True, text=True,
                             timeout=15, cwd="/", stdin=subprocess.DEVNULL).stdout.strip()
        if not win or "%" in win:
            return None
        path = subprocess.run(["wslpath", "-u", win], capture_output=True, text=True, timeout=15).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return None
    return path if path and os.path.isdir(path) else None
