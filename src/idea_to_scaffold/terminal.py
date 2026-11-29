"""Whether a file descriptor is a terminal that a person types at."""
from __future__ import annotations

import os
from typing import IO


def is_terminal(fd: int | IO) -> bool:
    """Whether `fd` (a file descriptor, or a stream such as sys.stdout) is a terminal that a person types at. A
    stream with no descriptor (a test's captured output) isn't one. On Windows `isatty` is true of any character device,
    NUL included, and NUL is what a tool usually gives a command as its stdin, so there the handle must also be a
    console."""
    try:
        if not isinstance(fd, int):
            fd = fd.fileno()
        if not os.isatty(fd):
            return False
        return os.name != "nt" or _windows_console(fd)
    except (OSError, ValueError, AttributeError):
        return False


def _windows_console(fd: int) -> bool:  # pragma: no cover - Windows only
    import ctypes
    import msvcrt
    from ctypes import wintypes

    get_mode = ctypes.WinDLL("kernel32", use_last_error=True).GetConsoleMode
    get_mode.argtypes = (wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD))
    get_mode.restype = wintypes.BOOL
    mode = wintypes.DWORD()
    return bool(get_mode(wintypes.HANDLE(msvcrt.get_osfhandle(fd)), ctypes.byref(mode)))
