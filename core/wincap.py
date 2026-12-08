# -*- coding: utf-8 -*-
"""抓指定窗口的画面（Windows GDI PrintWindow）。

用途：采集卡用 OpenCV 打不开/出黑帧时，可以让 OBS 去接采集卡，工具改为抓 OBS 的
「窗口投影」窗口——OBS 负责和采集卡打交道，我们只认像素。

为什么不用 cv2：cv2.VideoCapture 只能开摄像头设备，抓不了窗口。
PrintWindow + PW_RENDERFULLCONTENT 在 Win8.1+ 能抓到 D3D 渲染的窗口（OBS 预览），
但窗口不能最小化；抓的是客户区，尺寸不固定，调用方负责缩放到 1920×1080。

注意：窗口内容必须是"干净的游戏画面"（OBS 右键预览 → 窗口投影），
如果抓的是 OBS 主界面，画面里会带一堆面板，ROI 坐标全对不上。
"""
from __future__ import annotations

import ctypes
import time
from ctypes import wintypes

import numpy as np

user32 = ctypes.WinDLL("user32", use_last_error=True)
gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)

PW_RENDERFULLCONTENT = 0x00000002
PW_CLIENTONLY = 0x00000001
DIB_RGB_COLORS = 0
BI_RGB = 0


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wintypes.DWORD),
        ("biWidth", wintypes.LONG),
        ("biHeight", wintypes.LONG),
        ("biPlanes", wintypes.WORD),
        ("biBitCount", wintypes.WORD),
        ("biCompression", wintypes.DWORD),
        ("biSizeImage", wintypes.DWORD),
        ("biXPelsPerMeter", wintypes.LONG),
        ("biYPelsPerMeter", wintypes.LONG),
        ("biClrUsed", wintypes.DWORD),
        ("biClrImportant", wintypes.DWORD),
    ]


class BITMAPINFO(ctypes.Structure):
    _fields_ = [("bmiHeader", BITMAPINFOHEADER), ("bmiColors", wintypes.DWORD * 3)]


def _dpi_aware() -> None:
    try:
        # Per-Monitor V2，避免高 DPI 下客户区尺寸被系统缩放
        user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    except Exception:  # noqa: BLE001
        pass


_dpi_aware()


def find_window(title_part: str) -> tuple[int, str]:
    """按标题子串找可见窗口，多个命中时取客户区最大的那个。返回 (hwnd, 标题)。"""
    needle = (title_part or "").strip().lower()
    hits: list[tuple[int, str, int]] = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def _cb(hwnd, _lparam):
        if not user32.IsWindowVisible(hwnd) or user32.IsIconic(hwnd):
            return True
        n = user32.GetWindowTextLengthW(hwnd)
        if n <= 0:
            return True
        buf = ctypes.create_unicode_buffer(n + 1)
        user32.GetWindowTextW(hwnd, buf, n + 1)
        title = buf.value
        if not needle or needle in title.lower():
            rect = wintypes.RECT()
            user32.GetClientRect(hwnd, ctypes.byref(rect))
            hits.append((hwnd, title, int(rect.right) * int(rect.bottom)))
        return True

    user32.EnumWindows(_cb, 0)
    if not hits:
        return 0, ""
    hits.sort(key=lambda x: x[2], reverse=True)
    return hits[0][0], hits[0][1]


def list_windows(min_w: int = 320, min_h: int = 180) -> list[dict]:
    """列出可以作为采集源的顶层窗口（可见、有标题、客户区够大）。"""
    out: list[dict] = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def _cb(hwnd, _lparam):
        if not user32.IsWindowVisible(hwnd) or user32.IsIconic(hwnd):
            return True
        n = user32.GetWindowTextLengthW(hwnd)
        if n <= 0:
            return True
        buf = ctypes.create_unicode_buffer(n + 1)
        user32.GetWindowTextW(hwnd, buf, n + 1)
        title = buf.value.strip()
        if not title:
            return True
        rect = wintypes.RECT()
        user32.GetClientRect(hwnd, ctypes.byref(rect))
        w, h = int(rect.right), int(rect.bottom)
        if w < min_w or h < min_h:
            return True
        out.append({"hwnd": int(hwnd), "title": title, "w": w, "h": h})
        return True

    user32.EnumWindows(_cb, 0)
    # 同名窗口只留最大的那个
    best: dict[str, dict] = {}
    for item in out:
        old = best.get(item["title"])
        if old is None or item["w"] * item["h"] > old["w"] * old["h"]:
            best[item["title"]] = item
    return sorted(best.values(), key=lambda x: x["title"])


class WindowCapture:
    """和 cv2.VideoCapture 尽量同接口：read() / release() / get() / isOpened()。"""

    def __init__(self, title_part: str, width: int = 1920, height: int = 1080, log=print):
        self.title_part = title_part
        self.width = width
        self.height = height
        self.log = log
        self.hwnd = 0
        self.title = ""
        self._opened = False
        self._last_warn = 0.0
        self._grab(force=True)

    # ---------- 查找 / 抓帧 ----------
    def _grab(self, force: bool = False) -> np.ndarray | None:
        if force or not self.hwnd or not user32.IsWindow(self.hwnd):
            hwnd, title = find_window(self.title_part)
            if not hwnd:
                if time.time() - self._last_warn > 5:
                    self._last_warn = time.time()
                    self.log(f"[cap] 找不到标题包含「{self.title_part}」的窗口（别最小化）")
                return None
            self.hwnd, self.title = hwnd, title
            self.log(f"[cap] 窗口采集：{title}")

        rect = wintypes.RECT()
        if not user32.GetClientRect(self.hwnd, ctypes.byref(rect)):
            return None
        w, h = int(rect.right), int(rect.bottom)
        if w <= 0 or h <= 0:
            return None

        hdc = user32.GetDC(self.hwnd)
        if not hdc:
            return None
        mdc = gdi32.CreateCompatibleDC(hdc)
        bmp = gdi32.CreateCompatibleBitmap(hdc, w, h)
        old = gdi32.SelectObject(mdc, bmp)

        def _read_bits():
            info = BITMAPINFO()
            info.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
            info.bmiHeader.biWidth = w
            info.bmiHeader.biHeight = -h          # 负数 = 自上而下
            info.bmiHeader.biPlanes = 1
            info.bmiHeader.biBitCount = 32
            info.bmiHeader.biCompression = BI_RGB
            buf = ctypes.create_string_buffer(w * h * 4)
            got = gdi32.GetDIBits(mdc, bmp, 0, h, buf, ctypes.byref(info), DIB_RGB_COLORS)
            if not got:
                return None
            arr = np.frombuffer(buf.raw, dtype=np.uint8).reshape(h, w, 4)
            return arr[:, :, :3].copy()           # BGRA → BGR

        try:
            user32.PrintWindow(self.hwnd, mdc, PW_RENDERFULLCONTENT | PW_CLIENTONLY)
            arr = _read_bits()
            # D3D 窗口（OBS 投影）有时 PrintWindow 出来是全黑，再从屏幕 DC 补一次
            if arr is None or (float(arr.mean()) < 1.0 and float(arr.std()) < 2.0):
                screen = user32.GetDC(0)
                if screen:
                    pt = wintypes.POINT(0, 0)
                    user32.ClientToScreen(self.hwnd, ctypes.byref(pt))
                    gdi32.BitBlt(mdc, 0, 0, w, h, screen, pt.x, pt.y, 0x00CC0020)
                    user32.ReleaseDC(0, screen)
                    arr2 = _read_bits()
                    if arr2 is not None:
                        arr = arr2
            return arr
        finally:
            gdi32.SelectObject(mdc, old)
            gdi32.DeleteObject(bmp)
            gdi32.DeleteDC(mdc)
            user32.ReleaseDC(self.hwnd, hdc)

    # ---------- cv2 风格接口 ----------
    def isOpened(self) -> bool:  # noqa: N802 - 对齐 cv2
        self._opened = bool(self.hwnd and user32.IsWindow(self.hwnd))
        return self._opened

    def read(self):
        frame = self._grab()
        if frame is None:
            return False, None
        return True, frame

    def get(self, prop):
        try:
            import cv2
            if prop == cv2.CAP_PROP_FRAME_WIDTH:
                rect = wintypes.RECT()
                user32.GetClientRect(self.hwnd, ctypes.byref(rect))
                return float(rect.right)
            if prop == cv2.CAP_PROP_FRAME_HEIGHT:
                rect = wintypes.RECT()
                user32.GetClientRect(self.hwnd, ctypes.byref(rect))
                return float(rect.bottom)
        except Exception:  # noqa: BLE001
            pass
        return 0.0

    def release(self) -> None:
        self.hwnd = 0
