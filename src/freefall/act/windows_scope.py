"""Foreground-only capability for a named local window or explicitly granted document."""

from __future__ import annotations

import ctypes
import os
import time
from pathlib import Path

import win32gui as gui
import win32process

from .._win32 import ensure_dpi_aware
from .window_capture import Refused, capture_client


def require_unlocked():
    """WTSINFOEX level 1, Windows 10+."""

    class Info(ctypes.Structure):
        _fields_ = [
            ("level", ctypes.c_uint32),
            ("padding", ctypes.c_uint32),
            ("session", ctypes.c_uint32),
            ("state", ctypes.c_uint32),
            ("flags", ctypes.c_int32),
        ]

    session = ctypes.c_uint32()
    n = ctypes.c_uint32()
    data = ctypes.c_void_p()
    w = ctypes.windll.wtsapi32
    if not ctypes.windll.kernel32.ProcessIdToSessionId(os.getpid(), ctypes.byref(session)):
        raise Refused("cannot determine Windows session")
    if not w.WTSQuerySessionInformationW(0, session.value, 25, ctypes.byref(data), ctypes.byref(n)):
        raise Refused("cannot check Windows session")
    try:
        if n.value < ctypes.sizeof(Info):
            raise Refused("missing session details")
        info = Info.from_address(data.value)
        if (info.level, info.session, info.state, info.flags) != (1, session.value, 0, 1):
            raise Refused("Windows session is locked or inactive")
    finally:
        w.WTSFreeMemory(data)


def children(hwnd, cls):
    found = []

    def visit(child, _):
        if gui.IsWindowVisible(child) and gui.GetClassName(child) == cls:
            found.append(child)
        return True

    gui.EnumChildWindows(hwnd, visit, None)
    return found


class Scope:
    def __init__(self, hwnd, title, *, child=None, region=None):
        ensure_dpi_aware()
        self.window = hwnd
        self.title = title
        self.child = child or hwnd
        self.pid = win32process.GetWindowThreadProcessId(hwnd)[1]
        self.cursor = gui.GetCursorPos()
        self.region = region
        self.rect = self._rect()
        self.current()

    def _rect(self):
        x, y = gui.ClientToScreen(self.child, (0, 0))
        _, _, w, h = gui.GetClientRect(self.child)
        l, t, r, b = self.region or (0, 0, w, h)
        if not (0 <= l < r <= w and 0 <= t < b <= h):
            raise Refused("invalid client region")
        return x + l, y + t, x + r, y + b

    def current(self):
        require_unlocked()
        h = self.window
        if (
            gui.GetForegroundWindow() != h
            or not gui.IsWindowVisible(self.child)
            or gui.IsIconic(h)
            or (h != self.child and not gui.IsChild(h, self.child))
            or win32process.GetWindowThreadProcessId(h)[1] != self.pid
            or not self.title
            or gui.GetWindowText(h) != self.title
            or self._rect() != self.rect
        ):
            raise Refused("window changed or lost focus")
        if gui.GetCursorPos() != self.cursor or any(
            ctypes.windll.user32.GetAsyncKeyState(k) & 0x8000 for k in (1, 2, 16, 17, 18, 27)
        ):
            raise Refused("user takeover")
        return self.rect

    def capture(self):
        return capture_client(self.window, self.current)


class Documents:
    """Only local, explicitly attached non-executable documents. No model-supplied path or command."""

    def __init__(self, files):
        self.files = {}
        for file in files:
            path = Path(file)
            if not path.is_absolute() or path.drive.startswith("\\") or path.is_symlink():
                raise Refused("expected a local attachment")
            f = path.resolve(strict=True)
            if (
                not f.is_file()
                or f.drive.startswith("\\")
                or f.suffix.lower() not in {".txt", ".xlsx", ".docx", ".pdf", ".pptx", ".png", ".jpg"}
                or ":" in f.name
                or f.name.casefold() in self.files
                or any(not c.isprintable() for c in f.name)
            ):
                raise Refused("invalid or ambiguous document")
            self.files[f.name.casefold()] = (f, f.stat())
        if not 1 <= len(self.files) <= 24:
            raise Refused("attach 1 to 24 documents")

    def launch(self, name):
        require_unlocked()
        path, granted = self.files[name.casefold()]
        now = path.stat()
        if (
            not os.path.samestat(now, granted)
            or now.st_mtime_ns != granted.st_mtime_ns
            or now.st_size != granted.st_size
        ):
            raise Refused("attachment changed")
        os.startfile(str(path), "open")
        return path

    @staticmethod
    def wait(path, *, child_class=None, region=None, timeout=10):
        until = time.monotonic() + timeout
        while time.monotonic() < until:
            require_unlocked()
            hwnd = gui.GetForegroundWindow()
            title = gui.GetWindowText(hwnd)
            title_key = title.casefold()
            filename = path.name.casefold()
            if (title_key == filename or title_key.startswith(filename + " ")) and not gui.IsIconic(hwnd):
                matches = children(hwnd, child_class) if child_class else [hwnd]
                if len(matches) == 1:
                    return Scope(hwnd, title, child=matches[0], region=region)
            time.sleep(0.012)
        raise Refused("no matching foreground document")
