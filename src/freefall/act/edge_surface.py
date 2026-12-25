"""Foreground-only Windows input for a single, allowlisted Edge test surface.

The caller owns the test window and supplies a point/focus veto. This adapter has
no arbitrary command, shell, hotkey, clipboard or cross-window action path.
"""

import ctypes
import re
import time
import win32gui as gui
import win32process
from PIL import ImageGrab

from .._win32 import ensure_dpi_aware
from .windows import WindowsBackend
from .events import OSEvent


from .window_capture import Refused, capture_client


class EdgeSurface:
    def __init__(self, title, dimensions):
        ensure_dpi_aware()
        self.backend = WindowsBackend()
        self.title = title
        self.window = gui.GetForegroundWindow()
        self.pid = win32process.GetWindowThreadProcessId(self.window)[1]
        self.widget = self._widget(dimensions)
        self.rect = gui.GetWindowRect(self.widget)
        self.last_cursor = gui.GetCursorPos()
        self.current()

    def _widget(self, dimensions):
        candidates = []
        seen = []

        def visit(child, unused):
            if gui.GetClassName(child) == "Chrome_RenderWidgetHostHWND" and gui.IsWindowVisible(child):
                x, y, r, b = gui.GetWindowRect(child)
                seen.append((r - x, b - y))
                if (r - x, b - y) == dimensions:
                    candidates.append(child)
            return True

        gui.EnumChildWindows(self.window, visit, None)
        if len(candidates) != 1:
            raise Refused(f"no unique visible Edge content area of {dimensions}, found {seen}")
        return candidates[0]

    def current(self):
        if not (
            gui.GetForegroundWindow() == self.window
            and gui.IsWindowVisible(self.widget)
            and not gui.IsIconic(self.window)
            and gui.IsChild(self.window, self.widget)
            and gui.GetWindowText(self.window).startswith(self.title)
            and gui.GetClassName(self.window) == "Chrome_WidgetWin_1"
            and win32process.GetWindowThreadProcessId(self.window)[1] == self.pid
            and gui.GetWindowRect(self.widget) == self.rect
        ):
            raise Refused("target changed, moved or lost focus")
        if any(ctypes.windll.user32.GetAsyncKeyState(key) & 0x8000 for key in (1, 2, 16, 17, 18, 27)):
            raise Refused("user control detected")
        if gui.GetCursorPos() != self.last_cursor:
            raise Refused("pointer takeover")
        return self.rect

    def capture(self):
        box = self.current()
        frame = ImageGrab.grab(bbox=box, all_screens=True).convert("RGB")
        self.current()
        return frame

    def capture_client(self):
        """Render the foreground app alone, excluding external pointer overlays."""
        return capture_client(self.window, self.current)

    def click(self, point, allowed):
        x, y = point
        left, top, right, bottom = self.current()
        if not (0 <= x < right - left and 0 <= y < bottom - top and allowed(x, y)):
            raise Refused("point outside read-only controls")
        gx, gy = left + x, top + y
        self.current()
        owner = gui.WindowFromPoint((gx, gy))
        if owner != self.window and not gui.IsChild(self.window, owner):
            raise Refused("point covered")
        self.backend.post(OSEvent("mouse_move", gx, gy))
        time.sleep(0.03)
        # Quantizing SendInput's 16-bit absolute coordinates can land just
        # inside the adjacent pixel. Re-veto the actual landing point and
        # require it to remain stationary through the final check.
        ax, ay = gui.GetCursorPos()
        if max(abs(ax - gx), abs(ay - gy)) > 1:
            raise Refused(f"pointer left requested point by {ax - gx},{ay - gy}")
        self.last_cursor = (ax, ay)
        gx, gy = ax, ay
        x, y = ax - left, ay - top
        if not allowed(x, y):
            raise Refused("control changed on hover")
        self.current()
        owner = gui.WindowFromPoint((gx, gy))
        if owner != self.window and not gui.IsChild(self.window, owner):
            raise Refused("window over target")
        self.backend.post(OSEvent("mouse_down"))
        self.backend.post(OSEvent("mouse_up"))
        return x, y

    def type_identifier(self, value, focused):
        if not re.fullmatch(r"[A-Z0-9-]{3,28}", value) or not focused():
            raise Refused("not an empty, focused device search")
        self.current()
        self.backend.post(OSEvent("unicode", text=value))
