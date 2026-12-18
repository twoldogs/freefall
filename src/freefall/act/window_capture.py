"""Render just a verified client rectangle, with checks before and after."""

import ctypes

import win32gui as gui
from PIL import Image


class Refused(RuntimeError):
    pass


def capture_client(window, current):
    l, t, r, b = current()
    x, y = gui.ClientToScreen(window, (0, 0))
    _, _, w, h = gui.GetClientRect(window)
    if not (0 <= l - x < r - x <= w and 0 <= t - y < b - y <= h):
        raise Refused("viewport is not inside client")
    src = gui.GetDC(window)
    dc = bmp = old = None
    try:
        dc = gui.CreateCompatibleDC(src)
        bmp = gui.CreateCompatibleBitmap(src, w, h)
        old = gui.SelectObject(dc, bmp)
        ptr = ctypes.c_void_p
        if not ctypes.windll.user32.PrintWindow(ptr(window), ptr(int(dc)), 3):
            raise Refused("no window capture")
        buf = ctypes.create_string_buffer(w * h * 4)
        if ctypes.windll.gdi32.GetBitmapBits(ptr(int(bmp)), len(buf), buf) != len(buf):
            raise Refused("incomplete window capture")
        current()
        return Image.frombytes("RGB", (w, h), buf.raw, "raw", "BGRX", 0, 1).crop((l - x, t - y, r - x, b - y))
    finally:
        if old:
            gui.SelectObject(dc, old)
        if bmp:
            gui.DeleteObject(bmp)
        if dc:
            gui.DeleteDC(dc)
        gui.ReleaseDC(window, src)
