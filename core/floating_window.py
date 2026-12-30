# -*- coding: utf-8 -*-
"""极简悬浮窗的原生窗口控制（Windows）。

只负责同一个 pywebview 主窗口的悬浮外观：无标题栏、深色背景、大圆角、置顶、
预设位置、固定尺寸、指针拖动，以及恢复主窗口。悬停层完全在页面内部渲染。
不读写持久配置，也不接触状态机、采集、手柄或开房进程。
"""
from __future__ import annotations

import ctypes
import os
import threading
from ctypes import wintypes
from typing import Any

# CSS 像素；设置窗口时按窗口 DPI 换成物理像素。所有状态都是同一块两行大圆角胶囊。
CAPSULE_WIDTH = 300
CAPSULE_HEIGHT = 64
PRESET_MARGIN = 16
DARK_COLORREF = 0x00000000  # RGB(0, 0, 0)，纯净深黑


class _Margins(ctypes.Structure):
    _fields_ = [
        ("cxLeftWidth", ctypes.c_int),
        ("cxRightWidth", ctypes.c_int),
        ("cyTopHeight", ctypes.c_int),
        ("cyBottomHeight", ctypes.c_int),
    ]


class _DwmBlurBehind(ctypes.Structure):
    _fields_ = [
        ("dwFlags", wintypes.DWORD),
        ("fEnable", wintypes.BOOL),
        ("hRgnBlur", wintypes.HANDLE),
        ("fTransitionOnMaximized", wintypes.BOOL),
    ]


def compute_layout(scale: float, work: tuple[int, int, int, int],
                   anchor_right: int, anchor_top: int) -> tuple[int, int, int, int, int]:
    """返回 (x, y, width, height, radius)，单位物理像素。

    所有状态都使用同一个两行大圆角胶囊（半径等于高度一半）。悬停只在窗口内部
    叠加雾层和图标，不改变窗口尺寸、位置或圆角。以右边缘和顶部为锚点，接近
    工作区边缘时最小夹取，保证整块可点。
    """
    left, top, right, bottom = [int(v) for v in work]
    s = max(0.5, float(scale))
    width, height = int(round(CAPSULE_WIDTH * s)), int(round(CAPSULE_HEIGHT * s))
    radius = max(1, height // 2)
    width, height = max(1, width), max(1, height)
    width, height = min(width, max(1, right - left)), min(height, max(1, bottom - top))
    x = int(anchor_right) - width
    y = int(anchor_top)
    x = max(left, min(x, right - width))
    y = max(top, min(y, bottom - height))
    return x, y, width, height, radius


def drag_target(origin_rect: tuple[int, int, int, int],
                start_cursor: tuple[int, int], current_cursor: tuple[int, int],
                virtual_screen: tuple[int, int, int, int]) -> tuple[int, int, int, int]:
    """页面实时跟随鼠标：窗口尺寸不变，位置按鼠标总位移移动并留在虚拟桌面内。"""
    x, y, w, h = [int(v) for v in origin_rect]
    dx = int(current_cursor[0]) - int(start_cursor[0])
    dy = int(current_cursor[1]) - int(start_cursor[1])
    nx, ny = x + dx, y + dy
    vx, vy, vw, vh = [int(v) for v in virtual_screen]
    if vw > 0 and vh > 0:
        nx = max(vx, min(nx, vx + vw - w))
        ny = max(vy, min(ny, vy + vh - h))
    return nx, ny, w, h


class FloatingWindow:
    """单个主窗口的悬浮形态控制器；只在 Windows 上操作原生窗口，不保存状态。"""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._active = False
        self._topmost = True
        self._hwnd = 0
        self._saved_style = 0
        self._saved_exstyle = 0
        self._saved_rect: tuple[int, int, int, int] | None = None
        self._anchor_right = 0
        self._anchor_top = 0
        self._last_rect: tuple[int, int, int, int] | None = None
        self._last_radius = 0
        self._drag_active = False
        self._drag_cursor: tuple[int, int] | None = None
        self._drag_rect: tuple[int, int, int, int] | None = None
        self._saved_brush: int | None = None
        self._own_brush: int | None = None
        self._user32: Any = None
        self._gdi32: Any = None
        self._dwmapi: Any = None
        self._last_error = ""
        self._alpha_surface = False

    # ---------- Win32 接口 ----------
    def _api(self) -> bool:
        if os.name != "nt":
            self._last_error = "悬浮窗只支持 Windows"
            return False
        if self._user32 is not None and self._gdi32 is not None:
            return True
        try:
            u = ctypes.WinDLL("user32", use_last_error=True)
            g = ctypes.WinDLL("gdi32", use_last_error=True)
            u.GetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int]
            u.GetWindowLongPtrW.restype = ctypes.c_ssize_t
            u.SetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]
            u.SetWindowLongPtrW.restype = ctypes.c_ssize_t
            u.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
            u.GetWindowRect.restype = wintypes.BOOL
            u.SetWindowPos.argtypes = [
                wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
                ctypes.c_int, ctypes.c_int, ctypes.c_uint,
            ]
            u.SetWindowPos.restype = wintypes.BOOL
            u.SetWindowRgn.argtypes = [wintypes.HWND, ctypes.c_void_p, wintypes.BOOL]
            u.SetWindowRgn.restype = ctypes.c_int
            u.GetDpiForWindow.argtypes = [wintypes.HWND]
            u.GetDpiForWindow.restype = ctypes.c_uint
            u.GetDC.argtypes = [wintypes.HWND]
            u.GetDC.restype = wintypes.HDC
            u.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
            u.ReleaseDC.restype = ctypes.c_int
            u.SystemParametersInfoW.argtypes = [
                ctypes.c_uint, ctypes.c_uint, ctypes.c_void_p, ctypes.c_uint,
            ]
            u.SystemParametersInfoW.restype = wintypes.BOOL
            u.GetSystemMetrics.argtypes = [ctypes.c_int]
            u.GetSystemMetrics.restype = ctypes.c_int
            u.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
            u.GetCursorPos.restype = wintypes.BOOL
            u.GetClassLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int]
            u.GetClassLongPtrW.restype = ctypes.c_size_t
            u.SetClassLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_size_t]
            u.SetClassLongPtrW.restype = ctypes.c_size_t
            u.SetForegroundWindow.argtypes = [wintypes.HWND]
            u.SetForegroundWindow.restype = wintypes.BOOL
            g.CreateRoundRectRgn.argtypes = [ctypes.c_int] * 6
            g.CreateRoundRectRgn.restype = ctypes.c_void_p
            g.CreateRectRgn.argtypes = [ctypes.c_int] * 4
            g.CreateRectRgn.restype = ctypes.c_void_p
            g.CreateSolidBrush.argtypes = [wintypes.DWORD]
            g.CreateSolidBrush.restype = ctypes.c_void_p
            g.DeleteObject.argtypes = [ctypes.c_void_p]
            g.DeleteObject.restype = wintypes.BOOL
            g.GetDeviceCaps.argtypes = [wintypes.HDC, ctypes.c_int]
            g.GetDeviceCaps.restype = ctypes.c_int
            self._user32, self._gdi32 = u, g
            try:
                d = ctypes.WinDLL("dwmapi", use_last_error=True)
                d.DwmSetWindowAttribute.argtypes = [
                    wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD,
                ]
                d.DwmSetWindowAttribute.restype = ctypes.c_long
                d.DwmExtendFrameIntoClientArea.argtypes = [wintypes.HWND, ctypes.POINTER(_Margins)]
                d.DwmExtendFrameIntoClientArea.restype = ctypes.c_long
                d.DwmEnableBlurBehindWindow.argtypes = [wintypes.HWND, ctypes.c_void_p]
                d.DwmEnableBlurBehindWindow.restype = ctypes.c_long
                self._dwmapi = d
            except Exception:  # noqa: BLE001
                self._dwmapi = None
            return True
        except Exception as exc:  # noqa: BLE001
            self._last_error = f"加载窗口接口失败：{exc}"
            return False

    def _dpi_scale(self, hwnd: int) -> float:
        try:
            dpi = int(self._user32.GetDpiForWindow(int(hwnd)))
            if dpi > 0:
                return max(0.5, dpi / 96.0)
        except Exception:  # noqa: BLE001
            pass
        try:
            dc = self._user32.GetDC(0)
            dpi = int(self._gdi32.GetDeviceCaps(dc, 88))
            self._user32.ReleaseDC(0, dc)
            if dpi > 0:
                return max(0.5, dpi / 96.0)
        except Exception:  # noqa: BLE001
            pass
        return 1.0

    def _window_rect(self, hwnd: int) -> tuple[int, int, int, int] | None:
        r = wintypes.RECT()
        if not self._user32.GetWindowRect(int(hwnd), ctypes.byref(r)):
            return None
        return int(r.left), int(r.top), int(r.right), int(r.bottom)

    def _primary_work_area(self) -> tuple[int, int, int, int]:
        r = wintypes.RECT()
        try:
            if self._user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(r), 0):
                return int(r.left), int(r.top), int(r.right), int(r.bottom)
        except Exception:  # noqa: BLE001
            pass
        try:
            return 0, 0, int(self._user32.GetSystemMetrics(0)), int(self._user32.GetSystemMetrics(1))
        except Exception:  # noqa: BLE001
            return 0, 0, 1920, 1080

    def _set_rect(self, rect: tuple[int, int, int, int]) -> bool:
        x, y, w, h = rect
        return bool(self._user32.SetWindowPos(
            int(self._hwnd), None, int(x), int(y), int(w), int(h),
            0x0004 | 0x0010 | 0x0200,  # NOZORDER|NOACTIVATE|NOOWNERZORDER；允许移动和改尺寸
        ))

    def _set_region(self, width: int, height: int, radius: int) -> None:
        """只在稳定状态整次设置圆角形状；不参与鼠标悬停的逐帧动画。"""
        try:
            rgn = self._gdi32.CreateRoundRectRgn(
                0, 0, max(1, int(width)) + 1, max(1, int(height)) + 1,
                # GDI 这两个参数是圆角椭圆的“宽/高”（直径），所以半径要乘 2。
                # 折叠高 64 → 椭圆 64×64，得到真正半圆端头的大胶囊。
                max(0, int(radius)) * 2, max(0, int(radius)) * 2,
            )
            if rgn:
                if not self._user32.SetWindowRgn(int(self._hwnd), rgn, True):
                    self._gdi32.DeleteObject(rgn)
        except Exception:  # noqa: BLE001
            pass

    def _clear_region(self) -> None:
        try:
            self._user32.SetWindowRgn(int(self._hwnd), None, True)
        except Exception:  # noqa: BLE001
            pass

    def _set_alpha_surface(self, on: bool) -> bool:
        """在 DWM 外框关闭后启用逐像素 Alpha，让 CSS 圆角由浏览器抗锯齿。"""
        try:
            if self._dwmapi is None:
                return False
            if on:
                no_backdrop = ctypes.c_int(1)  # DWMSBT_NONE
                no_round = ctypes.c_int(1)     # DWMWCP_DONOTROUND
                self._dwmapi.DwmSetWindowAttribute(int(self._hwnd), 38, ctypes.byref(no_backdrop), 4)
                self._dwmapi.DwmSetWindowAttribute(int(self._hwnd), 33, ctypes.byref(no_round), 4)
            rgn = None
            if on:
                rgn = self._gdi32.CreateRectRgn(0, 0, -1, -1)
                if not rgn:
                    return False
            flags = 0x00000001 | (0x00000002 if on else 0)
            blur = _DwmBlurBehind(flags, bool(on), int(rgn) if rgn else None, False)
            try:
                result = self._dwmapi.DwmEnableBlurBehindWindow(int(self._hwnd), ctypes.byref(blur))
            finally:
                if rgn:
                    self._gdi32.DeleteObject(rgn)
            return int(result) == 0
        except Exception:  # noqa: BLE001
            return False

    def _set_shadow_frame(self, original: bool) -> None:
        """悬浮时移除外层玻璃阴影框，退出时恢复 pywebview 原本的 1px 扩展玻璃框与阴影。

        pywebview 创建窗口时默认开启 shadow：DwmExtendFrameIntoClientArea(1,1,1,1)
        并启用 DWM 非客户区渲染。这个外框不属于客户区，SetWindowRgn 也剪不到它；
        在深色小胶囊外就会形成一圈很显眼的浅色圆角底板。悬浮时必须显式关闭，
        不能只改我们自己的颜色或 CSS。
        """
        if self._dwmapi is None:
            return
        try:
            if original:
                margins = _Margins(1, 1, 1, 1)
                policy = 2  # DWMNCRP_ENABLED，与 pywebview 原设置一致
            else:
                margins = _Margins(0, 0, 0, 0)
                policy = 1  # DWMNCRP_DISABLED
            self._dwmapi.DwmExtendFrameIntoClientArea(int(self._hwnd), ctypes.byref(margins))
            value = ctypes.c_int(policy)
            self._dwmapi.DwmSetWindowAttribute(int(self._hwnd), 2, ctypes.byref(value), 4)
            self._user32.SetWindowPos(
                int(self._hwnd), None, 0, 0, 0, 0,
                0x0001 | 0x0002 | 0x0004 | 0x0010 | 0x0020,  # NOSIZE|NOMOVE|NOZORDER|NOACTIVATE|FRAMECHANGED
            )
        except Exception:  # noqa: BLE001
            pass

    def _set_topmost_native(self, on: bool) -> bool:
        try:
            insert = ctypes.c_void_p(-1 if on else -2)
            return bool(self._user32.SetWindowPos(
                int(self._hwnd), insert, 0, 0, 0, 0,
                0x0001 | 0x0002 | 0x0010,
            ))
        except Exception:  # noqa: BLE001
            return False

    def _apply_dark_chrome(self) -> None:
        """纯黑窗口底刷。悬浮轮廓由 Region 决定，不再叠加 DWM 边框/圆角属性。"""
        h = int(self._hwnd)
        try:
            self._saved_brush = int(self._user32.GetClassLongPtrW(h, -10) or 0)
            brush = self._gdi32.CreateSolidBrush(DARK_COLORREF)
            if brush:
                self._own_brush = int(brush)
                self._user32.SetClassLongPtrW(h, -10, int(brush))
        except Exception:  # noqa: BLE001
            pass

    def _restore_chrome(self) -> None:
        h = int(self._hwnd)
        try:
            if self._saved_brush is not None:
                self._user32.SetClassLongPtrW(h, -10, self._saved_brush)
            if self._own_brush:
                self._gdi32.DeleteObject(int(self._own_brush))
        except Exception:  # noqa: BLE001
            pass
        self._saved_brush = None
        self._own_brush = None

    def _apply_frameless(self, on: bool) -> bool:
        try:
            h = int(self._hwnd)
            if on:
                old = int(self._user32.GetWindowLongPtrW(h, -16)) & 0xFFFFFFFF
                old_ex = int(self._user32.GetWindowLongPtrW(h, -20)) & 0xFFFFFFFF
                self._saved_style, self._saved_exstyle = old, old_ex
                style = (old & ~(0x00C00000 | 0x00040000 | 0x00020000 | 0x00010000 | 0x00080000)) \
                    | 0x80000000  # WS_POPUP，去掉标题栏/可调边框/系统按钮
                ex = old_ex & ~(0x00000001 | 0x00000100 | 0x00000200)
            else:
                style, ex = self._saved_style, self._saved_exstyle
            self._user32.SetWindowLongPtrW(h, -16, style)
            self._user32.SetWindowLongPtrW(h, -20, ex)
            self._user32.SetWindowPos(
                h, None, 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0004 | 0x0010 | 0x0020,
            )
            return True
        except Exception as exc:  # noqa: BLE001
            self._last_error = f"切换悬浮窗边框失败：{exc}"
            return False

    # ---------- 对外操作 ----------
    def enter(self, hwnd: int, alpha_surface: bool = False) -> dict[str, Any]:
        """保存主窗口原位并切入悬浮窗；alpha_surface=True 时由已关闭外框的窗口做逐像素合成。"""
        with self._lock:
            if not self._api():
                return {"ok": False, "error": self._last_error}
            if self._active:
                return self._status_locked()
            try:
                hwnd = int(hwnd or 0)
                if not hwnd:
                    return {"ok": False, "error": "找不到程序窗口"}
                rect = self._window_rect(hwnd)
                if rect is None:
                    return {"ok": False, "error": "读取程序窗口位置失败"}
                self._hwnd = hwnd
                self._saved_rect = rect
                self._active = True
                self._drag_active = False
                self._topmost = True
                if not self._apply_frameless(True):
                    self._active = False
                    return {"ok": False, "error": self._last_error}
                self._apply_dark_chrome()
                # 必须在改 WS_POPUP 与 DWM 属性之后最后关闭，否则 FRAMECHANGED 会让系统把玻璃外框重新加回来。
                self._set_shadow_frame(False)
                self._alpha_surface = bool(alpha_surface) and self._set_alpha_surface(True)
                scale = self._dpi_scale(hwnd)
                work = self._primary_work_area()
                margin = int(round(PRESET_MARGIN * scale))
                # 预设位置：主屏工作区右上角，右边缘为锚点；每次进入都复位。
                self._anchor_right = int(work[2]) - margin
                self._anchor_top = int(work[1]) + margin
                x, y, w, h, radius = compute_layout(
                    scale, work, self._anchor_right, self._anchor_top)
                self._set_rect((x, y, w, h))
                # 即使 DWM 的逐像素 Alpha 已开启，也始终保留原生圆形裁剪作为第二道
                # 几何边界。WebView2 在某些还原/重组时序会短暂用默认白底重绘透明
                # 圆角外的矩形区域；只靠 Alpha 会出现四角白方块。GDI 裁剪不依赖
                # 浏览器背景是否透明，能保证窗口外轮廓始终是圆角；内部仍由 DWM
                # Alpha 合成文字与柔光，不改尺寸、悬停或拖动逻辑。
                self._set_region(w, h, radius)
                self._set_topmost_native(True)
                self._last_rect, self._last_radius = (x, y, w, h), radius
                return {"ok": True, "x": x, "y": y, "width": w, "height": h,
                        "radius": radius, "scale": scale, "topmost": True,
                        "alpha": self._alpha_surface}
            except Exception as exc:  # noqa: BLE001
                self._last_error = str(exc)
                return {"ok": False, "error": f"进入悬浮窗失败：{exc}"}

    def _status_locked(self) -> dict[str, Any]:
        return {"ok": self._active, "active": self._active, "topmost": self._topmost, "rect": self._last_rect,
                "dragging": self._drag_active}

    def set_topmost(self, on: bool) -> dict[str, Any]:
        with self._lock:
            if not self._active:
                return {"ok": False, "error": "悬浮窗不在活动状态"}
            self._topmost = bool(on)
            ok = self._set_topmost_native(self._topmost)
            return {"ok": bool(ok), "topmost": self._topmost}

    def _cursor_pos(self) -> tuple[int, int] | None:
        p = wintypes.POINT()
        try:
            if self._user32.GetCursorPos(ctypes.byref(p)):
                return int(p.x), int(p.y)
        except Exception:  # noqa: BLE001
            pass
        return None

    # ---------- 页面实时跟随鼠标拖动（不依赖标题栏消息循环） ----------
    def drag_begin(self) -> dict[str, Any]:
        with self._lock:
            if not self._active:
                return {"ok": False, "error": "悬浮窗不在活动状态"}
            try:
                rect = self._window_rect(self._hwnd)
                cur = self._cursor_pos()
                if rect is None or cur is None:
                    return {"ok": False, "error": "读取拖动起点失败"}
                self._drag_cursor = cur
                self._drag_rect = (rect[0], rect[1], rect[2] - rect[0], rect[3] - rect[1])
                self._drag_active = True
                return {"ok": True, "cursor": list(cur), "rect": list(self._drag_rect)}
            except Exception as exc:  # noqa: BLE001
                return {"ok": False, "error": f"开始拖动失败：{exc}"}

    def drag_move(self) -> dict[str, Any]:
        with self._lock:
            if not self._active or not self._drag_active or self._drag_cursor is None or self._drag_rect is None:
                return {"ok": False, "error": "当前没有正在拖动的悬浮窗"}
            try:
                cur = self._cursor_pos()
                if cur is None:
                    return {"ok": False, "error": "读取鼠标位置失败"}
                # 允许跨显示器移动；只在虚拟桌面边界夹取，避免拖到完全无法找回的位置。
                vx = int(self._user32.GetSystemMetrics(76))
                vy = int(self._user32.GetSystemMetrics(77))
                vw = int(self._user32.GetSystemMetrics(78))
                vh = int(self._user32.GetSystemMetrics(79))
                nx, ny, w, h = drag_target(
                    self._drag_rect, self._drag_cursor, cur, (vx, vy, vw, vh))
                if not self._set_rect((nx, ny, w, h)):
                    return {"ok": False, "error": "移动悬浮窗失败"}
                self._anchor_right, self._anchor_top = nx + w, ny
                self._last_rect = (nx, ny, w, h)
                return {"ok": True, "rect": [nx, ny, w, h]}
            except Exception as exc:  # noqa: BLE001
                return {"ok": False, "error": f"移动悬浮窗失败：{exc}"}

    def drag_end(self) -> dict[str, Any]:
        with self._lock:
            if not self._active:
                return {"ok": True, "active": False}
            self._drag_active = False
            self._drag_cursor = None
            self._drag_rect = None
            rect = self._window_rect(self._hwnd)
            if rect:
                self._anchor_right, self._anchor_top = rect[2], rect[1]
                self._last_rect = (rect[0], rect[1], rect[2] - rect[0], rect[3] - rect[1])
            return {"ok": True, "rect": list(self._last_rect) if self._last_rect else None}

    def restore(self) -> dict[str, Any]:
        """回主窗口：恢复原边框、原位置、取消置顶；不改动任何后台任务。"""
        with self._lock:
            if not self._active:
                return {"ok": True, "active": False}
            try:
                h = int(self._hwnd)
                self._drag_active = False
                if self._alpha_surface:
                    self._set_alpha_surface(False)
                    self._alpha_surface = False
                self._clear_region()
                self._set_topmost_native(False)
                self._apply_frameless(False)
                self._restore_chrome()
                self._set_shadow_frame(True)
                rect = self._saved_rect
                if rect:
                    x, y, w, hgt = rect[0], rect[1], rect[2] - rect[0], rect[3] - rect[1]
                    self._user32.SetWindowPos(
                        h, ctypes.c_void_p(-2), x, y, w, hgt,
                        0x0004 | 0x0010 | 0x0020,
                    )
                self._user32.SetForegroundWindow(h)
                self._active = False
                self._last_rect = None
                self._saved_rect = None
                self._last_radius = 0
                return {"ok": True, "active": False}
            except Exception as exc:  # noqa: BLE001
                return {"ok": False, "error": f"恢复主窗口失败：{exc}"}

    def status(self) -> dict[str, Any]:
        with self._lock:
            out = self._status_locked()
            out["last_error"] = self._last_error
            return out
