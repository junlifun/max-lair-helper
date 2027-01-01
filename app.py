# -*- coding: utf-8 -*-
"""入口：Flask 本地服务 + Edge 应用模式独立窗口。"""
from __future__ import annotations

import atexit
import ctypes
import json
import logging
import os
import re
import socket
import sys
import subprocess
import threading
import time
import webbrowser
from pathlib import Path
from typing import Any

# 2026-12-05：工具空闲时也把 16 核吃满（OpenCV 线程池空转 + 数学库多线程）。
# 在导入 core（会拉起 onnxruntime/OpenCV）之前就把线程数压下来。
os.environ.setdefault("OMP_NUM_THREADS", "2")
os.environ.setdefault("OPENBLAS_NUM_THREADS", "2")
os.environ.setdefault("MKL_NUM_THREADS", "2")
os.environ.setdefault("NUMEXPR_NUM_THREADS", "2")

from flask import Flask, jsonify, request, send_file, send_from_directory

from core import notify as notify_mod
from core import paths
from core import lan_firewall as lan_firewall_mod
from core import settings as settings_mod
from core.capture import Capture
from core.engine import Engine, StopRequested
from core.floating_window import FloatingWindow
from core.guard import LoadGuard
from core.launcher import HostLauncher
from core.local_update import LocalUpdate
from core.observer import Observer
from core.pad import PadClient, build_report
from core.padservice import PadService
from core.sprites import SpriteManager
from core.updater import Updater
from core.profiles import ProfileStore, new_profile, species_table
from core.templates import ALL_GROUPS, GROUPS, TemplateSet

# OpenCV 默认线程池会在两次调用之间空转（每个线程 ~75%），空闲时也能吃掉 10+ 核。
# 预览/缩放/模板匹配都是小图操作，单线程足够，且不再空转。
import cv2 as _cv2
_cv2.setNumThreads(1)


ROOT = Path(__file__).resolve().parent
UI_DIR = ROOT / "ui"
APP_VERSION = "0.4.15"   # 启动日志和界面右上角都会显示；正式版
_SOURCE_DIR = not (ROOT / "runtime").is_dir()
_TEST_UI = os.environ.get("MAXLAIR_TEST_UI") == "1" and _SOURCE_DIR
if _TEST_UI and not os.environ.get("MAXLAIR_DATA_DIR", "").strip():
    os.environ["MAXLAIR_DATA_DIR"] = str(ROOT / "test-data")
PORT = int(os.environ.get("MAXLAIR_PORT", "18790" if _SOURCE_DIR else "18766"))
WINDOW_TITLE = ("极巨大冒险助手 · 源码测试" if _TEST_UI
                else "极巨大冒险助手 · 源码模式" if _SOURCE_DIR
                else "极巨大冒险助手")


def _source_test_mode() -> bool:
    """源码测试模式：必须显式开启，且程序目录没有 runtime。"""
    if os.environ.get("MAXLAIR_TEST_UI") != "1":
        return False
    return not (paths.app_dir() / "runtime").is_dir()


def _mock_hardware_mode() -> bool:
    """源码测试模式：不碰采集卡、手柄、开房板，按钮由前端模拟。"""
    return _source_test_mode() and os.environ.get("MAXLAIR_MOCK_HARDWARE") == "1"


# 每趟平均用时（秒）：历史记录没有逐趟用时，优先用数据目录 run_ledger.json 的实测速率，
# 没有该文件时退回旧的中位数估值 601 秒。
_TRIP_EST_FALLBACK = 601.0
_TRIP_EST_CACHE: dict[str, Any] = {"key": "", "value": 0.0}


# 数据目录保留策略：自动清理只动诊断类大文件，不动统计/方案/闪光截图/宝可梦图片
STORAGE_KEEP: dict[str, Any] = {
    "dialog_days": 3,        # 对话采集截图/JSONL：只留最近 3 天
    "log_jpg_days": 3,       # 运行日志根目录的排查截图：只留最近 3 天
    "steps_days": 7,         # 逐趟步骤记录：只留最近 7 天
    "boss_judge_days": 7,    # 神兽判定截图：只留最近 7 天
    "updates_keep_zips": 2,  # 更新包缓存：只留最近 2 个 zip
}

# 采集无新帧时只重连、不停止引擎；重试间隔退避到每 5 分钟一次，避免反复开关采集卡。
CAP_WATCH_BACKOFF: tuple[float, ...] = (5.0, 10.0, 20.0, 30.0, 60.0, 120.0, 240.0, 300.0)
STORAGE_IDLE_POLL = 30.0


def _auto_storage_purge(api: "Api", delay: float = 20.0) -> None:
    """启动后延迟执行一次保留策略清理（测试模式不生效）。

    引擎正在运行时只等待、不清理；空闲后再执行，不为了清理去停止引擎。
    """
    if _TEST_UI or _mock_hardware_mode():
        return
    time.sleep(delay)
    while True:
        try:
            if getattr(api, "_shutting_down", False):
                return
            if getattr(api.engine, "running", False):
                time.sleep(STORAGE_IDLE_POLL)
                continue
            r = api.storage_purge(auto=True)
        except Exception as exc:  # noqa: BLE001
            try:
                api.log("warn", f"自动存储清理失败：{exc}")
            except Exception:  # noqa: BLE001
                pass
            return
        err = str((r or {}).get("error") or "")
        if (r or {}).get("ok") or not ("运行中" in err or "进行中" in err):
            return
        time.sleep(STORAGE_IDLE_POLL)


def trip_seconds_est() -> float:
    try:
        fp = paths.data_dir() / "run_ledger.json"
        st = fp.stat()
        key = f"{fp}|{st.st_mtime_ns}"
        if _TRIP_EST_CACHE["key"] != key:
            val = 0.0
            try:
                data = json.loads(fp.read_text(encoding="utf-8"))
                val = float(data.get("estimate_rate_s") or 0.0)
            except Exception:  # noqa: BLE001
                val = 0.0
            _TRIP_EST_CACHE.update(key=key, value=val)
        v = float(_TRIP_EST_CACHE["value"] or 0.0)
        return v if 60.0 <= v <= 7200.0 else _TRIP_EST_FALLBACK
    except Exception:  # noqa: BLE001
        return _TRIP_EST_FALLBACK


class Api:
    def __init__(self):
        paths.init()
        self.lock = threading.RLock()
        self.sprites = SpriteManager(log=self.log)
        self.updater = Updater(APP_VERSION, log=self.log)
        self.updater.on_shutdown = self._shutdown
        self.local_update = LocalUpdate()
        self.local_update.on_shutdown = self._shutdown
        self.just_updated: dict[str, Any] = {}
        try:
            import json as _json
            marker = paths.data_dir() / "update_pending.json"
            if marker.is_file():
                data = _json.loads(marker.read_text(encoding="utf-8"))
                if str(data.get("version") or "") == APP_VERSION:
                    self.just_updated = data
                marker.unlink(missing_ok=True)
        except Exception:
            pass
        self._started_at = time.time()
        self._restart_planned = False
        self.settings = settings_mod.load()
        cap = self.settings["capture"]
        self.capture = Capture(index=cap["index"], width=cap["width"], height=cap["height"],
                               fps=cap["fps"], save_dir=paths.captures_dir(),
                               backend=cap.get("backend", "auto"),
                               source=cap.get("source", "device"), window=cap.get("window", "OBS"),
                               device_name=cap.get("device_name", "HCL-UC300L"))
        self.templates = TemplateSet(paths.labels_dir())
        self.pad = PadClient(self.settings["pad"]["host"], self.settings["pad"]["port"])
        # 手柄服务：工具自己拉起 pokeldn.pad.service，不用再手动开 pokeldn 桌面端
        self.pad_service = PadService(log_cb=lambda line: self.log("pad", line))
        self.host = HostLauncher(log_cb=lambda line: self.log("host", line))
        self._host_lock = threading.Lock()   # 防止两个线程同时拉起开房进程（COM5 冲突）
        # 局域网开房只在用户点「本地局域网开房」时按需申请管理员授权；同一时刻只允许
        # 一个授权流程，避免连点弹出两个 UAC 或两个脚本同时改规则。
        self._lan_fw_lock = threading.Lock()
        # 本次「开始」的起点。新开始的首趟允许复用 engine_start 预开的房间；之后凡是
        # 在本趟开始前就已经在跑的开房进程，都可能是上一趟失败后残留的旧房间，不能复用
        # （旧进程会按自己的 300 秒上限退出，匹配界面却还在等，表现为“突然开房失败”）。
        self._host_run_floor = 0.0
        self.store = ProfileStore()
        self.logs: list[dict[str, Any]] = []
        self.log_seq = 0
        self._error_count = 0
        self._error_last_text = ""
        self._diag_lock = threading.RLock()
        self._diag_state: dict[str, Any] = {
            "running": False, "label": "", "done_bytes": 0, "total_bytes": 0,
            "done_files": 0, "total_files": 0, "error": "", "result": None,
        }
        # 调试「重开游戏→自动开启局域网→进入匹配页」独立线程；再次点击同一按钮
        # 通过 debug_lan_cancel 清 _alive，所有等待/按键前的 _check 会立即停下。
        self._debug_lan_lock = threading.Lock()
        self._debug_lan_running = False
        self._debug_lan_phase = ""
        self._debug_lan_message = ""
        self._debug_lan_started_at = 0.0
        self._debug_lan_cancel = threading.Event()
        self.engine = Engine(self.capture, self.templates, self.pad, on_log=self.log,
                            on_stat=self._on_stat, on_host=self._ensure_host,
                            on_timing=self._on_timing)
        self.floating = FloatingWindow()
        self._float_surface_on = False
        self.engine.host_status = lambda: self.host.status()
        self.engine.on_boss_shiny = self._on_boss_shiny
        self.engine.on_notify = self._on_notify
        flow_cfg = self.settings.get("flow") or {}
        # 用户上次保存的开关必须在冷启动时就应用到引擎，不能等再次保存设置。
        self.engine.apply_flow_settings(flow_cfg)
        dlg_cfg = self.settings.get("dialog") or {}
        _dlg_old = bool(dlg_cfg.get("enabled", False))
        self.engine.set_dialog_capture(
            bool(dlg_cfg.get("screenshot", _dlg_old)),
            bool(dlg_cfg.get("log", _dlg_old)),
        )
        self.engine.set_boss_judge_shot(bool((self.settings.get("debug") or {}).get("boss_judge_shot", False)))
        # 观察模式：复用同一个 OCR 实例，只读判页、不发按键
        self.observer = Observer(self.engine.ocr, self.templates)
        # 过载 / 卡死保护：过载先暂停，持续过载或长时间没动作再安全停止
        self.guard = LoadGuard(self.engine, self.log, settings_mod.load, on_stop=self._on_guard_stop)
        # 当前神兽的累计账本（跑的时候由 _on_stat 维护，切方案时重载）
        self._stat_id = ""
        self._stat_runs = 0
        self._stat_shinies = 0
        self._stat_boss = 0
        self.store.ensure_species()
        self._backfill_shiny_records()
        # 采集卡要在子进程里开，DSHOW 约 2 秒、MSMF 要 20 秒；放到后台，让界面先出来
        self._cap_starting = True
        self._last_ping = 0.0          # 页面心跳：断了就说明窗口关了
        self._shutting_down = False
        self._flash: dict[str, Any] = {"running": False}
        threading.Thread(target=self._capture_boot, daemon=True, name="capture-boot").start()
        threading.Thread(target=self._life_watch, daemon=True, name="life-watch").start()
        self.log("info", "助手已启动，正在连接采集卡…")
        # 手柄状态放到后台盯着：state 接口只读缓存，界面不会因为板子没连而卡住
        threading.Thread(target=self._pad_watch, daemon=True, name="pad-watch").start()
        # 开房板插没插也后台盯：列串口本身有几十毫秒，别放在 state() 里
        self.board_state: dict[str, Any] = {"online": False, "device": "", "error": "还没探测"}
        threading.Thread(target=self._board_watch, daemon=True, name="board-watch").start()
        # 开机自动拉起手柄服务（可在设置页关掉）；失败只记日志，不影响其他功能
        threading.Thread(target=self._pad_boot, daemon=True, name="pad-boot").start()
        threading.Thread(target=self._cap_watch, daemon=True, name="cap-watch").start()
        if not _mock_hardware_mode():
            atexit.register(self.pad_service.stop)
        atexit.register(self.capture.stop)
        atexit.register(self.host.stop)

    # ---------- 生命周期：页面关了就把后台全停掉 ----------
    @staticmethod
    def _app_hwnd() -> int:
        """找本进程的主窗口句柄：按进程枚举，不依赖窗口标题（标题会跟 HTML <title> 变）。"""
        try:
            import ctypes
            import os
            from ctypes import wintypes
            user32 = ctypes.windll.user32
            pid = os.getpid()
            found = []

            @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
            def _cb(hwnd, _lparam):
                p = wintypes.DWORD()
                user32.GetWindowThreadProcessId(hwnd, ctypes.byref(p))
                if p.value == pid:
                    length = user32.GetWindowTextLengthW(hwnd)
                    if length > 0 and user32.IsWindowVisible(hwnd):
                        found.append(int(hwnd))
                return True

            user32.EnumWindows(_cb, 0)
            return found[0] if found else 0
        except Exception:  # noqa: BLE001
            return 0

    @staticmethod
    def _window_present() -> bool:
        """本进程的应用窗口是否还存在（最小化也算存在）。

        WebView2 窗口最小化后会暂停/节流页面定时器，原来的 ping 会断掉；
        不能把“最小化”误判成“窗口关闭”。这里只把真正不可见且没有最小化
        的窗口当成关闭，保留原来的隐藏窗口兜底逻辑。
        """
        try:
            import ctypes
            import os
            from ctypes import wintypes

            user32 = ctypes.windll.user32
            pid = os.getpid()
            found = []

            @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
            def _cb(hwnd, _lparam):
                p = wintypes.DWORD()
                user32.GetWindowThreadProcessId(hwnd, ctypes.byref(p))
                if p.value == pid and user32.GetWindowTextLengthW(hwnd) > 0:
                    if user32.IsWindowVisible(hwnd) or user32.IsIconic(hwnd):
                        found.append(int(hwnd))
                return True

            user32.EnumWindows(_cb, 0)
            return bool(found)
        except Exception:  # noqa: BLE001
            return False

    def mini_window(self, on: bool, topmost: bool = True) -> dict[str, Any]:
        """小窗挂机：切到小尺寸；topmost=True 时置顶（默认）。关掉时恢复大窗口。"""
        try:
            import webview
            win = webview.windows[0] if webview.windows else None
            if win is not None:
                # pywebview 的 resize 在这台机器上按“物理像素”处理：
                # 150% 缩放下传 468x660，实际 CSS 只有 317x479，小窗内容会被挤爆。
                # 这里按窗口 DPI 放大，保证 CSS 尺寸就是 468x660。
                scale = 1.0
                center = None
                try:
                    import ctypes
                    native = getattr(win, "native", None)
                    hwnd0 = 0
                    if native is not None:
                        hh = native.Handle
                        hwnd0 = int(hh.ToInt64()) if hasattr(hh, "ToInt64") else int(hh)
                    if not hwnd0:
                        hwnd0 = ctypes.windll.user32.FindWindowW(None, "极巨大冒险助手")
                    if hwnd0:
                        dpi = int(ctypes.windll.user32.GetDpiForWindow(hwnd0))
                        if dpi > 0:
                            scale = max(1.0, dpi / 96.0)
                        class R(ctypes.Structure):
                            _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                                        ("right", ctypes.c_long), ("bottom", ctypes.c_long)]
                        r = R()
                        if ctypes.windll.user32.GetWindowRect(hwnd0, ctypes.byref(r)):
                            center = ((r.left + r.right) // 2, (r.top + r.bottom) // 2)
                except Exception:  # noqa: BLE001
                    scale = 1.0
                if on:
                    win.resize(int(400 * scale), int(640 * scale))
                else:
                    win.resize(int(1217 * scale), int(877 * scale))
                if center:
                    _place_window_center(win, center[0], center[1])
                _clamp_window(win)
        except Exception:  # noqa: BLE001
            pass
        try:
            import ctypes
            hwnd = self._app_hwnd() or ctypes.windll.user32.FindWindowW(None, "极巨大冒险助手")
            if hwnd:
                HWND_TOPMOST, HWND_NOTOPMOST = -1, -2
                want_top = bool(on) and bool(topmost)
                # 先用 pywebview 自己的置顶属性（走它内部正确的窗口句柄）
                try:
                    win.on_top = want_top
                except Exception:  # noqa: BLE001
                    pass
                ok_pos = False
                try:
                    u = ctypes.windll.user32
                    u.SetWindowPos.argtypes = [ctypes.c_void_p, ctypes.c_void_p,
                                               ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                               ctypes.c_int, ctypes.c_uint]
                    u.SetWindowPos.restype = ctypes.c_bool
                    ok_pos = bool(u.SetWindowPos(
                        ctypes.c_void_p(hwnd),
                        ctypes.c_void_p(HWND_TOPMOST if want_top else HWND_NOTOPMOST),
                        0, 0, 0, 0, 0x0001 | 0x0002))
                except Exception:  # noqa: BLE001
                    ok_pos = False
                self.log("info", f"小窗置顶={want_top}（pywebview+SetWindowPos，结果 {ok_pos}）")
                return {"ok": True, "hwnd": int(hwnd), "top": want_top, "setpos": ok_pos}
        except Exception:  # noqa: BLE001
            pass
        return {"ok": True}

    def ping(self) -> dict[str, Any]:
        self._last_ping = time.time()
        return {"ok": True}

    # ---------- 极简悬浮窗（只是同一个主窗口的外观模式，不是第二实例） ----------
    def _float_surface(self, on: bool) -> bool:
        """用 DWMBLURBEHIND 的逐像素 Alpha 合成 CSS 圆角；退出时恢复宿主与 WebView 底色。"""
        window = globals().get("_APP_WINDOW")
        native = getattr(window, "native", None)
        if window is None or native is None:
            return False
        try:
            import clr  # noqa: F401  由 pywebview 的 pythonnet 运行时提供
            from System import Action
            from System.Drawing import Color
        except Exception as exc:  # noqa: BLE001
            self.log("warn", f"悬浮窗透明合成不可用，改用整窗圆角裁剪：{exc}")
            return False
        try:
            if on:
                def apply_on() -> None:
                    native.BackColor = Color.Black
                    native.webview.DefaultBackgroundColor = Color.FromArgb(0, 0, 0, 0)
                native.Invoke(Action(apply_on))
            else:
                raw = str(getattr(window, "background_color", "#ffffff") or "#ffffff").lstrip("#")
                r, g, b = int(raw[0:2], 16), int(raw[2:4], 16), int(raw[4:6], 16)
                def apply_off() -> None:
                    native.BackColor = Color.FromArgb(255, r, g, b)
                    native.webview.DefaultBackgroundColor = Color.FromArgb(255, r, g, b)
                native.Invoke(Action(apply_off))
            self._float_surface_on = bool(on)
            return True
        except Exception as exc:  # noqa: BLE001
            self.log("warn", f"切换悬浮窗透明合成失败：{exc}")
            return False

    def float_enter(self, shape: str = "capsule") -> dict[str, Any]:
        surface_ok = self._float_surface(True)
        result = self.floating.enter(self._app_hwnd(), alpha_surface=surface_ok)
        if result.get("ok"):
            if surface_ok:
                # pywebview 在切无边框/移动窗口后可能让 WebView2 重新使用默认背景；
                # 原生圆角裁剪已兜底，这里再补一次透明表面，确保圆角外始终透出桌面。
                self._float_surface(True)
            self.log("info", "已进入极简悬浮窗模式")
        else:
            self._float_surface(False)
            self.log("warn", f"进入悬浮窗失败：{result.get('error') or '未知错误'}")
        return result

    def float_topmost(self, on: bool = True) -> dict[str, Any]:
        return self.floating.set_topmost(bool(on))

    def float_drag_begin(self) -> dict[str, Any]:
        return self.floating.drag_begin()

    def float_drag_move(self) -> dict[str, Any]:
        return self.floating.drag_move()

    def float_drag_end(self) -> dict[str, Any]:
        return self.floating.drag_end()

    def float_restore(self) -> dict[str, Any]:
        if self._float_surface_on:
            self._float_surface(False)
        result = self.floating.restore()
        if result.get("ok"):
            self.log("info", "已退出悬浮窗并恢复主窗口")
        return result

    def quit(self) -> dict[str, Any]:
        """界面点「退出程序」：任务在跑就先弹原生确认，再停后台、退出。"""
        def run() -> None:
            if self.engine.running and not self._confirm_close():
                return
            self._shutdown("界面点了退出")
        threading.Thread(target=run, daemon=True).start()
        return {"ok": True}

    @staticmethod
    def _confirm_close() -> bool:
        """窗口关了但任务还在跑：弹一个 Windows 原生确认框。True = 停止并退出。"""
        try:
            import ctypes
            user32 = ctypes.WinDLL("user32", use_last_error=True)
            MB_YESNO, MB_ICONWARNING, MB_TOPMOST, MB_SETFOREGROUND = 0x4, 0x30, 0x40000, 0x10000
            IDYES = 6
            text = "窗口已经关闭，但任务还在运行。\n\n是否停止任务并退出？\n（30 秒不选 = 停止退出）"
            title = "极巨大冒险助手"
            fn = getattr(user32, "MessageBoxTimeoutW", None)
            if fn is not None:
                ret = fn(None, text, title, MB_YESNO | MB_ICONWARNING | MB_TOPMOST | MB_SETFOREGROUND, 0, 30000)
            else:
                ret = user32.MessageBoxW(None, text, title,
                                         MB_YESNO | MB_ICONWARNING | MB_TOPMOST | MB_SETFOREGROUND)
            return int(ret) == IDYES
        except Exception:  # noqa: BLE001
            return True

    def _life_watch(self) -> None:
        """页面每 2.5 秒 ping 一次；12 秒没有心跳 = 窗口关了。

        任务在跑的时候先问一句（Windows 原生框，不是浏览器弹窗）：
        选「否」就让它继续跑，窗口没了也不影响。
        """
        time.sleep(6)
        while True:
            time.sleep(2.0)
            if not self._last_ping or time.time() - self._last_ping <= 12:
                continue
            # 窗口最小化时 WebView2 会暂停页面定时器，ping 会暂时断掉；
            # 只要窗口还在（最小化/恢复中），就不能当成“窗口已关闭”。
            if self._window_present():
                self._last_ping = time.time()
                continue
            if self.engine.running:
                if not self._confirm_close():
                    # 用户选了「继续运行」：把心跳当成刚恢复，别再来烦
                    self._last_ping = time.time()
                    continue
            self._shutdown("窗口已关闭")
            return

    def _on_boss_shiny(self) -> None:
        """神兽闪光：不做任何反应，直接退出整个程序（不会再启动）。"""
        def go() -> None:
            time.sleep(1.5)
            try:
                self.log("warn", "【铁律】神兽闪光 → 程序退出，后续不会再启动")
            except Exception:  # noqa: BLE001
                pass
            self._shutdown("神兽闪光，程序退出")
        threading.Thread(target=go, daemon=True, name="boss-shiny-exit").start()

    def _notify_detached(self, cfg: dict[str, Any], subject: str, body: str, image: str = "") -> bool:
        """神兽闪光专用：把发邮件交给一个脱离的子进程，主程序立刻退出，不被 SMTP 拖住。"""
        try:
            code = ("import os,json,sys; from core import notify; "
                    "d=json.loads(os.environ['DSH_NOTIFY']); "
                    "ok,err=notify.send(d['cfg'], d['subject'], d['body'], d.get('image','')); "
                    "sys.exit(0 if ok else 1)")
            env = os.environ.copy()
            env["DSH_NOTIFY"] = json.dumps({"cfg": cfg, "subject": subject, "body": body,
                                             "image": image},
                                           ensure_ascii=False)
            env["PYTHONPATH"] = str(ROOT) + os.pathsep + env.get("PYTHONPATH", "")
            subprocess.Popen(
                [sys.executable, "-c", code], cwd=str(ROOT), env=env,
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                creationflags=0x00000008 | 0x00000200,   # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
                close_fds=True,
            )
            return True
        except Exception:  # noqa: BLE001
            return False

    def _on_notify(self, kind: str, name: str, score: float, boss: bool, extra: str,
                   image: str = "") -> None:
        """引擎发现闪光、检查未完成或异常停机未恢复时回调；只发通知，不碰游戏。"""
        try:
            cfg = self.settings.get("notify") or {}
            if not cfg.get("enabled"):
                return
            if kind == "stopped_unrecovered":
                # 通用兜底与专属告警去重：只有本轮专属告警的类别确实已开启（会发）才跳过；
                # 用户关掉「闪光检查未完成」等专属项后，通用兜底仍能提醒这类停手。
                flags = {"boss": "on_boss_shiny", "normal": "on_normal_shiny",
                         "incomplete": "on_incomplete"}
                raised = {k[0] for k in getattr(self.engine, "_notified", set())
                          if isinstance(k, tuple) and k}
                if any(cfg.get(flags[k], True) is not False for k in raised if k in flags):
                    return
            flag = {"boss": "on_boss_shiny", "normal": "on_normal_shiny",
                    "incomplete": "on_incomplete",
                    "stopped_unrecovered": "on_stopped_unrecovered"}.get(str(kind))
            if flag and cfg.get(flag, True) is False:
                return
            prof = self.engine.profile or {}
            who = str(prof.get("name") or "?")
            sp = prof.get("species")
            seed = str(prof.get("seed") or "")
            when = time.strftime("%Y-%m-%d %H:%M:%S")
            if kind == "boss":
                subject = f"【出闪·神兽】{name or who} ★ {score:.0f}分"
                body = (f"神兽闪光！\n\n"
                        f"宝可梦：{name or '未读出'}\n"
                        f"方案：{who}（#{sp}，seed {seed or '随机'}）\n"
                        f"判定：{score:.0f} 分（神兽）\n"
                        f"时间：{when}\n"
                        f"本趟：第 {self.engine.trips + 1} 趟\n"
                        f"状态：已立即停手，不按任何键；程序会按设置退出或停在详情页。\n"
                        f"请尽快手动带走并保存！\n"
                        + ("截图见附件。\n" if image else "")
                        + f"{extra}")
            elif kind == "normal":
                subject = f"【出闪·普通】{name or who} ★ {score:.0f}分"
                body = (f"本趟发现普通闪光（神兽未闪）。\n\n"
                        f"宝可梦：{name or '未读出'}\n"
                        f"方案：{who}（#{sp}）\n"
                        f"判定：{score:.0f} 分\n"
                        f"时间：{when}\n"
                        + ("截图见附件。\n" if image else "")
                        + f"{extra}")
            elif kind == "incomplete":
                subject = f"【闪光检查未完成】{who}"
                body = (f"本趟闪光检查没有跑完，可能漏看神兽闪光。\n\n"
                        f"方案：{who}（#{sp}）\n"
                        f"时间：{when}\n"
                        f"工具已安全停下，请人工确认。\n"
                        f"{extra}")
            elif kind == "stopped_unrecovered":
                auto = "开" if getattr(self.engine, "_auto_recover", False) else "关"
                subject = f"【异常停止·未自动重开】{who}"
                body = (f"自动化已经停止，并且没有重启游戏来继续。\n\n"
                        f"方案：{who}（#{sp}，seed {seed or '随机'}）\n"
                        f"时间：{when}\n"
                        f"原因：{extra or '未提供原因'}\n"
                        f"本趟：第 {self.engine.trips + 1} 趟\n"
                        f"自动重开游戏开关：{auto}\n"
                        f"神兽闪停手：{'是' if boss else '否'}\n\n"
                        f"程序没有自动重开游戏继续。请查看游戏/采集卡状态，确认后手动处理。")
            else:
                return

            if kind in {"boss", "stopped_unrecovered"}:
                # 神兽闪会退出，停机告警旁可能触发程序自动重启：交给脱离的子进程，
                # 主程序不被 SMTP 的 4~10 秒拖住，退出后也能把邮件发完。
                if self._notify_detached(cfg, subject, body, image):
                    self.log("info", ("出闪通知" if kind == "boss" else "停机告警")
                             + "已交给后台进程发送（不阻塞退出/重启）")
                else:
                    ok, err = notify_mod.send(cfg, subject, body, image=image)
                    self.log("info" if ok else "warn",
                             ("通知已发送：" if ok else "通知发送失败：") + (err or subject))
            else:
                def run() -> None:
                    ok, err = notify_mod.send(cfg, subject, body, image=image)
                    self.log("info" if ok else "warn",
                             ("通知已发送：" if ok else "通知发送失败：") + (err or subject))
                threading.Thread(target=run, daemon=True, name="notify").start()
        except Exception as exc:  # noqa: BLE001
            try:
                self.log("warn", f"通知回调出错：{exc}")
            except Exception:  # noqa: BLE001
                pass

    def notify_test(self) -> dict[str, Any]:
        """设置页的「发送测试邮件」。"""
        cfg = self.settings.get("notify") or {}
        ok, err = notify_mod.send(cfg, "【测试】极巨大冒险助手",
                                  "这是一封测试邮件。\n如果你收到它，说明 QQ 邮箱通知配置正确。\n"
                                  + time.strftime("%Y-%m-%d %H:%M:%S"))
        if ok:
            self.log("info", "测试通知已发送")
            return {"ok": True}
        self.log("warn", f"测试通知失败：{err}")
        return {"ok": False, "error": err}

    def update_check(self) -> dict[str, Any]:
        return self.updater.check()

    def update_install(self) -> dict[str, Any]:
        return self.updater.install()

    def update_pause(self) -> dict[str, Any]:
        return self.updater.pause()

    def update_resume(self) -> dict[str, Any]:
        return self.updater.resume()

    def update_cancel(self) -> dict[str, Any]:
        return self.updater.cancel()

    def update_status(self) -> dict[str, Any]:
        return self.updater.status()

    def sprite_status(self) -> dict[str, Any]:
        return {"ok": True, **self.sprites.status()}

    def sprite_style(self, style: str = "") -> dict[str, Any]:
        if not str(style or "").strip():
            return {"ok": True, **self.sprites.status()}
        return self.sprites.set_style(style)

    def sprite_download(self, kind: str = "all", style: str = "") -> dict[str, Any]:
        kind = str(kind or "all").strip().lower()
        if kind not in ("all", "legendary", "normal"):
            kind = "all"
        return self.sprites.start(only_missing=True, kind=kind, style=style)

    def sprite_clear(self, style: str = "") -> dict[str, Any]:
        return self.sprites.clear(style)

    def _on_guard_stop(self, reason: str) -> None:
        """保护停止后，如果用户允许，就自动重启程序（不自动继续任务）。"""
        try:
            flow = settings_mod.load().get("flow") or {}
            if flow.get("auto_restart"):
                self._schedule_restart(f"保护停止（{reason}）")
        except Exception:  # noqa: BLE001
            pass

    def _schedule_restart(self, reason: str) -> None:
        if getattr(self, "_restart_planned", False):
            return
        # 神兽闪 = 正常运行里的“安全停止”，不是错误；任何自动重启都不允许（铁律）
        if getattr(self.engine, "_safety_stop", False) or getattr(self.engine, "_boss_shiny_hit", False):
            self.log("warn", "【铁律】已遇到过神兽闪光 → 不执行自动重启")
            return
        self._restart_planned = True
        self.log("warn", f"自动重启：{reason} → 程序会重新打开（任务不会自动继续）")

        def go() -> None:
            time.sleep(3)
            # 3 秒里可能刚好认出神兽闪：再确认一次，绝不重启
            if getattr(self.engine, "_safety_stop", False) or getattr(self.engine, "_boss_shiny_hit", False):
                self.log("warn", "【铁律】这 3 秒里已遇到神兽闪光 → 取消自动重启")
                self._restart_planned = False
                return
            try:
                exe = sys.executable
                script = str(ROOT / "app.py")
                # 延迟 8 秒再拉起新实例，等旧实例把端口/手柄服务放掉
                cmd = f'timeout /t 8 /nobreak >nul & start "" "{exe}" "{script}"'
                subprocess.Popen(["cmd", "/c", cmd], cwd=str(ROOT),
                                 creationflags=0x00000008 | 0x00000200,
                                 close_fds=True)
            except Exception as exc:  # noqa: BLE001
                self.log("error", f"自动重启失败：{exc}")
            self._shutdown("自动重启")

        threading.Thread(target=go, daemon=True, name="auto-restart").start()

    def restart_watch(self) -> None:
        """每 60 秒看一眼：开了自动重启、连续运行超过 N 小时、且已经空闲 2 分钟 → 重启。"""
        while True:
            time.sleep(60)
            try:
                flow = settings_mod.load().get("flow") or {}
                if not flow.get("auto_restart"):
                    continue
                hours = float(flow.get("auto_restart_hours") or 4)
                if time.time() - self._started_at < hours * 3600:
                    continue
                if self.engine.running:
                    continue
                if time.time() - getattr(self.engine, "_last_activity", 0) < 120:
                    continue
                self._schedule_restart(f"已连续运行 {hours:g} 小时")
            except Exception:  # noqa: BLE001
                pass

    def start_guard(self) -> None:
        try:
            if (settings_mod.load().get("flow") or {}).get("load_guard", True):
                self.guard.start()
        except Exception:  # noqa: BLE001
            pass

    def _shutdown(self, reason: str) -> None:
        if self._shutting_down:
            return
        self._shutting_down = True
        try:
            self.guard.stop()
        except Exception:  # noqa: BLE001
            pass
        try:
            self.log("warn", f"正在退出：{reason}")
        except Exception:  # noqa: BLE001
            pass
        def _stop_all() -> None:
            items = [("engine", self.engine.stop), ("capture", self.capture.stop),
                     ("host", self.host.stop)]
            if not _mock_hardware_mode():
                items.append(("pad", self.pad_service.stop))
            for name, fn in items:
                try:
                    fn()
                except Exception as exc:  # noqa: BLE001
                    try:
                        self.log("warn", f"退出时停止 {name} 失败：{exc}")
                    except Exception:  # noqa: BLE001
                        pass

        # 有超时：任何一个 stop 卡住都不能让进程赖着不走
        worker = threading.Thread(target=_stop_all, daemon=True)
        worker.start()
        worker.join(timeout=6.0)
        if not _mock_hardware_mode():
            _cleanup_owned_children(include_owner=True)
        os._exit(0)

    def _cap_watch(self) -> None:
        """画面卡死看门狗：子进程 read 阻塞时帧会停住，自动重连采集卡。

        只负责退避重连，永不停止引擎。进入无帧时提示一次、恢复时提示一次，
        中间每次重连都安静执行，不逐次刷日志；看门狗线程本身不放弃。
        """
        time.sleep(8)
        state: dict[str, Any] = {}
        while True:
            try:
                self._cap_watch_tick(state, time.time())
            except Exception:  # noqa: BLE001 - 看门狗不能死
                pass
            time.sleep(5)

    def _cap_watch_tick(self, state: dict[str, Any], now: float) -> None:
        """执行一次采集看门狗判定（不停止引擎；拆出来供回归测试）。

        state 跨轮保留，只记录本次无帧事故的起点、已重连次数和下次允许重连时间。
        """
        if getattr(self, "_cap_starting", False):
            return
        cap = getattr(self, "capture", None)
        if cap is None or not cap.running:
            return
        try:
            stale = max(0.0, float(cap.stale()))
        except (AttributeError, TypeError, ValueError):
            return
        if stale <= 10.0:
            if state.get("outage"):
                waited = float(state.get("stale_at_start") or 0.0) + max(
                    0.0, now - float(state.get("since") or now)
                )
                attempts = int(state.get("attempts") or 0)
                self.log(
                    "info",
                    f"采集画面已恢复新帧（无新帧约 {waited:.0f} 秒，期间重连 {attempts} 次）",
                )
            state.update(outage=False, since=0.0, stale_at_start=0.0,
                         attempts=0, next_at=0.0)
            return
        if not state.get("outage"):
            state.update(outage=True, since=now, stale_at_start=stale,
                         attempts=0, next_at=0.0)
            self.log(
                "warn",
                f"采集画面已 {stale:.0f} 秒没有新帧：继续重连采集卡，不自动停止引擎",
            )
        if now >= float(state.get("next_at") or 0.0):
            idx = min(int(state.get("attempts") or 0), len(CAP_WATCH_BACKOFF) - 1)
            delay = CAP_WATCH_BACKOFF[idx]
            state["attempts"] = int(state.get("attempts") or 0) + 1
            state["next_at"] = now + delay
            # quiet：重连过程不逐次写日志，只在上面进入/恢复时各提示一次。
            self.capture_restart(quiet=True)

    def _pad_boot(self) -> None:
        """开机自动拉起手柄服务并连板子。服务已经有人开了就直接复用。"""
        if _mock_hardware_mode():
            self.log("info", "源码测试模式：不连接手柄/开房板")
            return
        cfg = self.settings.get("pad") or {}
        if not cfg.get("autostart", True):
            self.log("info", "手柄服务未设置自动启动（设置页可以打开）")
            return
        ok, note = self.pad_service.start()
        if not ok:
            self.log("warn", f"手柄服务没起来：{note}")
            return
        if note:
            self.log("info", note)
        else:
            self.log("info", "手柄服务已启动，等它监听 47800…")
        self._pad_connect_soon()

    def _pad_connect_soon(self) -> None:
        for _ in range(40):
            if self.pad.port_open():
                break
            time.sleep(0.25)
        if not self.pad.port_open():
            self.log("warn", "手柄服务 10 秒内没监听 47800，去设置页看服务日志")
            return
        self._pad_ensure_board()

    def _pad_ensure_board(self) -> None:
        """让服务真的去连板子。

        `pad.connect()` 只是把 TCP 连到 47800，不会让服务去找板子；
        服务是懒连接的，必须发一次 connect 指令（它会扫 BLE / 试串口）。
        这一步可能要十几秒，所以放在后台线程里跑。
        """
        try:
            self.pad.call("connect", timeout=45)
            self.log("info", "已让手柄服务去连板子（蓝牙 / 串口），几秒后看「控制」灯")
        except Exception as exc:  # noqa: BLE001 - 连不上板子不能打断主流程
            self.log("warn", f"让服务连板子失败：{exc}")

    def _pad_watch(self) -> None:
        """每 4 秒探一次手柄服务，结果写进 pad.last_status 供界面读取。"""
        while True:
            try:
                if self.pad.port_open():
                    self.pad.last_status = self.pad.safe_status()
                else:
                    self.pad.last_status = {
                        "ok": False, "connected": False,
                        "error": f"手柄服务没开（{self.pad.host}:{self.pad.port}）",
                    }
            except Exception:  # noqa: BLE001 - 探测线程不能死
                pass
            time.sleep(4.0)

    def _board_watch(self) -> None:
        """每 4 秒刷新一次「环境实况」：开房板插没插、密钥在不在、用哪个 Python。

        全是本地检查（枚举串口 + 几次 is_file），不打开端口、不改任何东西，
        所以可以放心轮询；界面设置页那些只读值就是从这里来的，用户不用手填。
        """
        while True:
            try:
                st = self.host.port_present(self.settings)
                host_cfg = self.settings.get("host") or {}
                kp = self.host.keys_path(host_cfg)
                st["keys_path"] = str(kp)
                st["keys_ok"] = kp.is_file()
                st["radio"] = self.host.radio_port(host_cfg)
                st["use_lan"] = bool(host_cfg.get("use_lan", True))
                st["python"] = settings_mod.python_exe(self.settings)
                python_ok = Path(st["python"]).is_file()
                st["python_ok"] = python_ok
                st["repo_ok"] = (settings_mod.repo_path(self.settings) / "bin" / "swsh_host.py").is_file()
                self.board_state = st
            except Exception as exc:  # noqa: BLE001 - 探测线程不能死
                self.board_state = {"online": False, "device": "", "error": str(exc)}
            time.sleep(4.0)

    # ---------- 日志 ----------
    def log(self, level: str, message: str, **data) -> None:
        with self.lock:
            self.log_seq += 1
            self.logs.append({
                "id": self.log_seq,
                "time": time.strftime("%H:%M:%S"),
                "level": str(level),
                "message": str(message),
                "data": data,
            })
            if len(self.logs) > 1200:
                del self.logs[:-800]
        # 同时落盘：重启后还能翻旧账（排错用）
        try:
            path = paths.logs_dir() / "engine.log"
            if path.exists() and path.stat().st_size > 4 * 1024 * 1024:
                path.replace(path.with_suffix(".1.log"))
            with open(path, "a", encoding="utf-8") as fh:
                fh.write(f"{time.strftime('%m-%d %H:%M:%S')} [{level}] {message}\n")
        except OSError:
            pass

    def get_logs(self, count: int = 80) -> list[dict[str, Any]]:
        with self.lock:
            return self.logs[-max(1, min(600, int(count))):]

    def clear_logs(self) -> None:
        with self.lock:
            self.log_seq += 1
            self.logs.clear()
            self.logs.append({
                "id": self.log_seq, "time": time.strftime("%H:%M:%S"),
                "level": "info", "message": "日志已清空", "data": {},
            })

    # ---------- 诊断文件：查看 / 清理 ----------
    @staticmethod
    def _dir_usage(root: Path) -> tuple[int, int]:
        """返回目录的 (总字节数, 文件数)。只统计，不读取文件内容。"""
        total = 0
        count = 0
        if not root.is_dir():
            return total, count
        try:
            for base, _dirs, names in os.walk(root, followlinks=False):
                for name in names:
                    p = Path(base) / name
                    try:
                        st = p.stat()
                    except OSError:
                        continue
                    if p.is_file():
                        total += int(st.st_size)
                        count += 1
        except OSError:
            pass
        return total, count

    @staticmethod
    def _purge_dir_by_age(root: Path, days: float, exts: tuple[str, ...] | None = None,
                          preserve: set[Path] | None = None) -> tuple[int, int]:
        """删除 root 下 mtime 早于 days 天的旧文件（顺带删空目录），返回 (删除数, 释放字节)。"""
        removed = 0
        freed = 0
        if not root.is_dir():
            return removed, freed
        cutoff = time.time() - float(days) * 86400.0
        preserve = preserve or set()
        try:
            for base, dirs, names in os.walk(root, topdown=False, followlinks=False):
                for name in names:
                    p = Path(base) / name
                    try:
                        if p.resolve() in preserve:
                            continue
                        if exts is not None and p.suffix.lower() not in exts:
                            continue
                        st = p.stat()
                        if st.st_mtime >= cutoff or not p.is_file():
                            continue
                        p.unlink()
                        removed += 1
                        freed += int(st.st_size)
                    except OSError:
                        continue
                for d in dirs:
                    try:
                        dp = Path(base) / d
                        if dp.is_dir() and not any(dp.iterdir()):
                            dp.rmdir()
                    except OSError:
                        continue
        except OSError:
            pass
        return removed, freed

    def _purge_updates_keep(self, root: Path, keep: int) -> tuple[int, int]:
        """更新包缓存只保留最近 keep 个 zip；正在选用的本地更新包永远保留。"""
        removed = 0
        freed = 0
        if not root.is_dir():
            return removed, freed
        preserve: set[Path] = set()
        manual = getattr(self.local_update, "_manual", None)
        if isinstance(manual, dict):
            try:
                mp = Path(str(manual.get("path") or "")).resolve()
                if mp.is_file():
                    preserve.add(mp)
            except OSError:
                pass
        zips: list[Path] = []
        try:
            for p in root.glob("*.zip"):
                try:
                    if p.is_file():
                        zips.append(p)
                except OSError:
                    continue
            zips.sort(key=lambda p: p.stat().st_mtime, reverse=True)
        except OSError:
            zips = []
        for p in zips[max(0, int(keep)):]:
            try:
                if p.resolve() in preserve:
                    continue
                sz = p.stat().st_size
                p.unlink()
                removed += 1
                freed += int(sz)
            except OSError:
                continue
        n, b = self._purge_dir_by_age(root, 7, exts=(".tmp", ".part"))
        return removed + n, freed + b

    def storage_purge(self, auto: bool = False) -> dict[str, Any]:
        """按保留策略清理诊断类旧文件（后台执行，只删超过保留天数的旧数据）。"""
        if _TEST_UI or _mock_hardware_mode():
            return {"ok": False, "error": "测试模式不执行清理", "removed": 0, "bytes": 0,
                    "details": {}, "policy": dict(STORAGE_KEEP)}
        if self.engine.running:
            return {"ok": False, "error": "自动化运行中，先停止再清理", "removed": 0, "bytes": 0,
                    "details": {}, "policy": dict(STORAGE_KEEP)}
        if getattr(self, "_purge_running", False):
            return {"ok": False, "error": "上一次清理还在进行中，稍等再试", "removed": 0, "bytes": 0,
                    "details": {}, "policy": dict(STORAGE_KEEP)}
        self._purge_running = True
        if not auto:
            self.log("info", "开始按保留策略清理旧数据（超过保留期的诊断文件会删除，最近的保留）…")
        threading.Thread(target=self._storage_purge_worker, args=(bool(auto),),
                         daemon=True, name="storage-purge").start()
        return {"ok": True, "started": True, "policy": dict(STORAGE_KEEP)}

    def _storage_purge_worker(self, auto: bool = False) -> None:
        try:
            # 自动清理可能刚排上队引擎就启动了；运行中一律不删，避免动到正在写入的日志。
            if self.engine.running:
                self.log("info", "自动化运行中，本次清理已跳过（空闲后再执行）")
                return
            logs = paths.logs_dir()
            details: dict[str, dict[str, int]] = {}
            n, b = self._purge_dir_by_age(paths.dialog_dir(), STORAGE_KEEP["dialog_days"])
            details["dialog"] = {"removed": n, "bytes": b}
            n, b = self._purge_dir_by_age(paths.boss_judge_dir(), STORAGE_KEEP["boss_judge_days"])
            details["boss_judge"] = {"removed": n, "bytes": b}
            n, b = self._purge_dir_by_age(logs / "steps", STORAGE_KEEP["steps_days"])
            details["steps"] = {"removed": n, "bytes": b}
            n, b = self._purge_dir_by_age(logs, STORAGE_KEEP["log_jpg_days"],
                                          exts=(".jpg", ".jpeg", ".png"))
            details["log_images"] = {"removed": n, "bytes": b}
            n, b = self._purge_updates_keep(paths.cache_dir() / "updates",
                                            STORAGE_KEEP["updates_keep_zips"])
            details["updates"] = {"removed": n, "bytes": b}
            removed = sum(v["removed"] for v in details.values())
            freed = sum(v["bytes"] for v in details.values())
            if removed:
                self.log("info", f"存储清理（{'自动' if auto else '手动'}）：删除 {removed} 个旧文件，"
                                  f"释放约 {freed / 1048576:.1f} MB（保留最近 {STORAGE_KEEP['dialog_days']} 天对话、"
                                  f"{STORAGE_KEEP['boss_judge_days']} 天判定图、{STORAGE_KEEP['steps_days']} 天逐趟记录、"
                                  f"最近 {STORAGE_KEEP['updates_keep_zips']} 个更新包）")
            elif not auto:
                self.log("info", "存储清理完成：没有超过保留期的旧文件")
        except Exception as exc:  # noqa: BLE001
            self.log("warn", f"存储清理失败：{exc}")
        finally:
            self._purge_running = False

    def logs_info(self) -> dict[str, Any]:
        """列出日志/诊断占用的空间和可查看的日志文件。只读。"""
        categories = [
            ("logs", "运行日志与排查图", paths.logs_dir(), True,
             "engine/app/采集/手柄的运行记录、逐趟步骤，以及识别失败时的排查图；用于追查问题和回溯流程。"),
            ("dialog", "对话采集", paths.dialog_dir(), True,
             "只有手动开启「对话采集」才生成：游戏对话的截图和逐句 JSONL，用来校对识图，不参与闪光判定。"),
            ("boss_judge", "神兽判定截图", paths.boss_judge_dir(), True,
             "只有开启调试「神兽判定页面截图」才生成：每次到达神兽判定详情页的整页图，供人工复盘；不参与闪光判定。"),
            ("updates", "更新包缓存", paths.cache_dir() / "updates", True,
             "检查/下载程序更新留下的安装包与缓存，可重新下载；正在下载或正在选用的本地更新包会保留。"),
            ("captures", "闪光截图（保留）", paths.captures_dir(), False,
             "程序判定为闪光时保存的证据图，包含神兽和普通闪光。属于实闪记录，不参与清理。"),
            ("sprites", "宝可梦图片（保留）", paths.sprites_dir(), False,
             "界面和方案列表使用的宝可梦图标/立绘缓存；删后会重新生成，为避免界面缺图默认保留。"),
            ("webview", "网页缓存（保留）", paths.webview_dir(), False,
             "界面窗口的浏览器缓存；不含方案统计，程序运行时占用中，默认保留。"),
            ("backups", "方案备份（保留）", paths.data_dir() / "backups", False,
             "修改方案、升级迁移前自动保存的备份，用于恢复配置和统计，默认保留。"),
        ]
        items = []
        for key, label, root, cleanable, desc in categories:
            size, count = self._dir_usage(root)
            items.append({"key": key, "label": label, "bytes": size,
                          "files": count, "cleanable": cleanable, "desc": desc})

        base = paths.logs_dir()
        files: list[dict[str, Any]] = []
        text_ext = {".log", ".txt", ".jsonl", ".json"}
        try:
            top = [p for p in base.iterdir() if p.is_file()] if base.is_dir() else []
            step_root = base / "steps"
            steps = (sorted((p for p in step_root.rglob("*.jsonl") if p.is_file()),
                            key=lambda p: p.stat().st_mtime, reverse=True)[:20]
                     if step_root.is_dir() else [])
            for p in top + steps:
                try:
                    st = p.stat()
                    files.append({
                        "rel": p.relative_to(base).as_posix(),
                        "name": p.name,
                        "bytes": int(st.st_size),
                        "mtime": int(st.st_mtime),
                        "viewable": p.suffix.lower() in text_ext,
                        "steps": step_root in p.parents,
                    })
                except OSError:
                    continue
        except OSError:
            pass
        files.sort(key=lambda x: x["mtime"], reverse=True)
        running = bool(self.engine.running)
        update_status = ""
        try:
            update_status = str(self.updater.status().get("status") or "")
        except Exception:  # noqa: BLE001
            pass
        return {"items": items, "files": files, "running": running,
                "update_status": update_status, "data_dir": str(paths.data_dir()),
                "policy": dict(STORAGE_KEEP)}

    def log_tail(self, rel: str = "engine.log", max_bytes: int = 65536) -> dict[str, Any]:
        """读取 logs/ 下某个文本日志的最后一段。路径必须严格在 logs 内。"""
        base = paths.logs_dir().resolve()
        try:
            target = (base / str(rel or "")).resolve()
            if target == base or base not in target.parents:
                return {"ok": False, "error": "只能查看日志目录内的文件"}
            if not target.is_file():
                return {"ok": False, "error": "日志文件不存在"}
            if target.suffix.lower() not in {".log", ".txt", ".jsonl", ".json"}:
                return {"ok": False, "error": "图片日志请打开日志目录查看"}
            size = target.stat().st_size
            limit = max(8192, min(262144, int(max_bytes or 65536)))
            with target.open("rb") as fh:
                fh.seek(max(0, size - limit))
                raw = fh.read(limit)
            return {"ok": True, "name": target.name,
                    "rel": target.relative_to(base).as_posix(),
                    "bytes": size, "text": raw.decode("utf-8", errors="replace"),
                    "truncated": size > limit}
        except OSError as exc:
            return {"ok": False, "error": f"读取日志失败：{exc}"}

    @staticmethod
    def _clear_contents(root: Path, preserve: set[Path] | None = None,
                        truncate_suffixes: set[str] | None = None,
                        on_progress: Any = None) -> dict[str, int]:
        """清空一个目录的内容，保留目录本身和 preserve 中的已暂存更新包。

        正在被进程占用的文本日志不能 unlink，但可以清空内容；这样清空日志后，
        后续仍然会继续写入同一文件，不会让正在运行的服务失去日志句柄。
        """
        out = {"removed": 0, "bytes": 0, "failed": 0, "kept": 0, "truncated": 0}
        if not root.is_dir():
            return out
        keep = {p.resolve() for p in (preserve or set())}
        truncate = {str(x).lower() for x in (truncate_suffixes or set())}
        try:
            entries = sorted(root.rglob("*"), key=lambda p: len(p.parts), reverse=True)
        except OSError:
            out["failed"] += 1
            return out
        for p in entries:
            try:
                if p.is_symlink() or p.is_file():
                    if p.resolve() in keep:
                        out["kept"] += 1
                        continue
                    size = 0
                    try:
                        size = p.stat().st_size
                    except OSError:
                        pass
                    try:
                        p.unlink()
                        out["removed"] += 1
                        out["bytes"] += size
                        if on_progress:
                            on_progress(size)
                    except OSError:
                        if p.is_symlink() or p.suffix.lower() not in truncate:
                            raise
                        # Windows 上被打开的日志不能删除，但可以 truncate。
                        with p.open("wb"):
                            pass
                        out["removed"] += 1
                        out["bytes"] += size
                        out["truncated"] += 1
                        if on_progress:
                            on_progress(size)
                elif p.is_dir():
                    p.rmdir()
            except OSError:
                out["failed"] += 1
        return out

    DIAG_SCOPES = ("logs", "dialog", "boss_judge", "updates")

    @classmethod
    def _diag_scope_tuple(cls, scope: Any) -> tuple[str, ...]:
        """把 all/单个 key/勾选 key 列表规范成去重元组；未知范围一律拒绝。"""
        if isinstance(scope, str):
            raw = list(cls.DIAG_SCOPES) if scope == "all" else [scope]
        elif isinstance(scope, (list, tuple)):
            raw = [str(x) for x in scope]
        else:
            return ()
        if not raw or any(x not in cls.DIAG_SCOPES for x in raw):
            return ()
        return tuple(dict.fromkeys(raw))

    def clear_diagnostics(self, scope: Any = "all") -> dict[str, Any]:
        """清理勾选的诊断分类；只允许 logs/dialog/boss_judge/updates，绝不碰真闪图/方案/备份。"""
        if self.engine.running:
            return {"ok": False, "error": "自动化正在运行，先停止后再清理诊断文件"}
        scopes = self._diag_scope_tuple(scope)
        if not scopes:
            return {"ok": False, "error": "不支持的清理范围"}
        if "updates" in scopes:
            status = str(self.updater.status().get("status") or "")
            if status in {"downloading", "paused", "installing", "cancelling"}:
                return {"ok": False, "error": "更新任务正在进行，稍后再清理更新包缓存"}
        targets = {
            "logs": paths.logs_dir(),
            "dialog": paths.dialog_dir(),
            "boss_judge": paths.boss_judge_dir(),
            "updates": paths.cache_dir() / "updates",
        }
        preserve: set[Path] = set()
        manual = getattr(self.local_update, "_manual", None)
        if "updates" in scopes and isinstance(manual, dict):
            try:
                staged = Path(str(manual.get("path") or "")).resolve()
                if staged.is_file() and targets["updates"].resolve() in staged.parents:
                    preserve.add(staged)
            except OSError:
                pass
        details: dict[str, dict[str, int]] = {}
        for key in scopes:
            details[key] = self._clear_contents(
                targets[key], preserve if key == "updates" else None,
                {".log", ".txt", ".jsonl", ".json"} if key in {"logs", "dialog"} else set(),
            )
        if "logs" in scopes:
            self.clear_logs()
        return {
            "ok": True,
            "removed": sum(x["removed"] for x in details.values()),
            "bytes": sum(x["bytes"] for x in details.values()),
            "failed": sum(x["failed"] for x in details.values()),
            "kept": sum(x["kept"] for x in details.values()),
            "truncated": sum(x["truncated"] for x in details.values()),
            "details": details,
        }

    def start_clear_diagnostics(self, scope: Any = "all") -> dict[str, Any]:
        """后台清理诊断文件，立即返回；前端轮询 diagnostics_clean_status 看进度。"""
        if self.engine.running:
            return {"ok": False, "error": "自动化正在运行，先停止后再清理诊断文件"}
        scopes = self._diag_scope_tuple(scope)
        if not scopes:
            return {"ok": False, "error": "不支持的清理范围"}
        if "updates" in scopes:
            status = str(self.updater.status().get("status") or "")
            if status in {"downloading", "paused", "installing", "cancelling"}:
                return {"ok": False, "error": "更新任务正在进行，稍后再清理更新包缓存"}
        with self._diag_lock:
            if self._diag_state.get("running"):
                return {"ok": False, "error": "已有清理任务正在进行，请稍候"}
            self._diag_state = {
                "running": True, "label": "正在统计占用…",
                "done_bytes": 0, "total_bytes": 0,
                "done_files": 0, "total_files": 0,
                "error": "", "result": None,
            }
        threading.Thread(target=self._diagnostics_worker, args=(scopes,),
                         daemon=True, name="clean-diagnostics").start()
        return {"ok": True, "started": True}

    def diagnostics_clean_status(self) -> dict[str, Any]:
        with self._diag_lock:
            return dict(self._diag_state)

    def _diagnostics_worker(self, scopes: tuple[str, ...]) -> None:
        targets = {
            "logs": paths.logs_dir(),
            "dialog": paths.dialog_dir(),
            "boss_judge": paths.boss_judge_dir(),
            "updates": paths.cache_dir() / "updates",
        }
        labels = {"logs": "正在清理运行日志…",
                  "dialog": "正在清理对话截图与日志…",
                  "boss_judge": "正在清理神兽判定截图…",
                  "updates": "正在清理更新包缓存…"}
        try:
            totals: dict[str, tuple[int, int]] = {}
            for key in scopes:
                totals[key] = self._dir_usage(targets[key])
            total_bytes = sum(x[0] for x in totals.values())
            total_files = sum(x[1] for x in totals.values())
            with self._diag_lock:
                self._diag_state.update({
                    "total_bytes": total_bytes, "total_files": total_files,
                })
            preserve: set[Path] = set()
            manual = getattr(self.local_update, "_manual", None)
            if "updates" in scopes and isinstance(manual, dict):
                try:
                    staged = Path(str(manual.get("path") or "")).resolve()
                    if staged.is_file() and targets["updates"].resolve() in staged.parents:
                        preserve.add(staged)
                except OSError:
                    pass
            details: dict[str, dict[str, int]] = {}
            for key in scopes:
                with self._diag_lock:
                    self._diag_state["label"] = labels[key]

                def on_progress(size: int) -> None:
                    with self._diag_lock:
                        self._diag_state["done_bytes"] += int(size or 0)
                        self._diag_state["done_files"] += 1

                details[key] = self._clear_contents(
                    targets[key], preserve if key == "updates" else None,
                    {".log", ".txt", ".jsonl", ".json"} if key in {"logs", "dialog"} else set(),
                    on_progress,
                )
            if "logs" in scopes:
                self.clear_logs()
            result = {
                "ok": True,
                "removed": sum(x["removed"] for x in details.values()),
                "bytes": sum(x["bytes"] for x in details.values()),
                "failed": sum(x["failed"] for x in details.values()),
                "kept": sum(x["kept"] for x in details.values()),
                "truncated": sum(x["truncated"] for x in details.values()),
                "details": details,
            }
            with self._diag_lock:
                self._diag_state.update({
                    "running": False, "label": "清理完成",
                    "done_bytes": total_bytes, "done_files": total_files,
                    "result": result, "error": "",
                })
        except Exception as exc:  # noqa: BLE001
            with self._diag_lock:
                self._diag_state.update({
                    "running": False, "label": "清理失败", "error": str(exc),
                })

    # ---------- 每只神兽的账本 ----------
    def _load_stat(self, profile: dict[str, Any]) -> None:
        self._stat_id = str(profile.get("id") or "")
        st = profile.get("stats") or {}
        self._stat_runs = max(0, int(st.get("runs") or 0))
        self._stat_shinies = max(0, int(st.get("shinies") or 0))

    def _on_stat(self, kind: str, profile: dict[str, Any]) -> None:
        """引擎每跑完一趟调一次。直接落盘，程序被强杀也不丢计数。"""
        pid = str((profile or {}).get("id") or "")
        if not pid:
            return
        if pid != self._stat_id:
            self._load_stat(profile)
        # win/fail 是完整跑完一趟的两种结果，各同时记一次总运行；
        # recover 只在游戏重开成功后记帐，不增加总运行。兼容旧调用 run（只计总趟）。
        runs = 1 if kind in ("run", "win", "fail") else 0
        wins = 1 if kind == "win" else 0
        fails = 1 if kind == "fail" else 0
        recoveries = 1 if kind == "recover" else 0
        shinies = 1 if kind == "shiny" else 0
        boss = 1 if kind == "shiny_boss" else 0
        try:
            row = self.store.bump_stats(
                pid, runs=runs, wins=wins, fails=fails, recoveries=recoveries,
                shinies=shinies, boss_shinies=boss)
        except Exception as exc:  # noqa: BLE001
            self.log("warn", f"计数写入失败：{exc}")
            return
        if row:
            st = row.get("stats") or {}
            self._stat_runs = int(st.get("runs") or 0)
            self._stat_shinies = int(st.get("shinies") or 0)
            self._stat_boss = int(st.get("boss_shinies") or 0)
        # 神兽闪光自动标记该宝可梦已闪；用户仍可手动取消或重新标记。
        if kind == "shiny_boss" and pid:
            try:
                now = time.strftime("%Y-%m-%d %H:%M")
                self.store.set_mark(pid, now)
                self.log("info", f"神兽闪光 → 自动标记 {row.get('name') if row else pid} 已闪")
            except Exception as exc:  # noqa: BLE001
                self.log("warn", f"自动标记已闪失败：{exc}")

    def _on_timing(self, profile: dict[str, Any], timings: list[dict[str, Any]]) -> None:
        """引擎只在正常 B 不带走结算后调用；保存时间轴，不碰统计/配置。"""
        pid = str((profile or {}).get("id") or "")
        if not pid:
            return
        try:
            row = self.store.set_timings(pid, timings)
            if row is not None:
                profile["timings"] = row.get("timings") or []
        except Exception as exc:  # noqa: BLE001
            self.log("warn", f"时间轴写入失败：{exc}")

    def _stat_payload(self) -> dict[str, Any]:
        session = int(self.engine.session_trips)
        return {
            "id": self._stat_id,
            "runs": self._stat_runs,
            "shinies": self._stat_shinies,
            "boss_shinies": getattr(self, "_stat_boss", 0),
            "session": session,
            # 之前 = 总 - 本次；不能为负（换过方案或刚清过账本时会短暂出现）
            "before": max(0, self._stat_runs - session),
            "avg": round(self._stat_runs / self._stat_shinies, 1) if self._stat_shinies else 0,
        }

    def mark_shiny(self, profile_id: str = "") -> dict[str, Any]:
        """手动记一次闪光：结算阶段程序不判闪，由人确认后点一下。"""
        pid = str(profile_id or self._stat_id or "")
        if not pid:
            return {"ok": False, "error": "还没选中神兽"}
        row = self.store.bump_stats(pid, shinies=1)
        if row:
            st = row.get("stats") or {}
            self._stat_id = pid
            self._stat_runs = int(st.get("runs") or 0)
            self._stat_shinies = int(st.get("shinies") or 0)
        if self.engine.profile and str(self.engine.profile.get("id")) == pid:
            self.engine.mark_shiny()
        name = (row or {}).get("name") or pid
        try:
            self.engine._record_shiny(name, "", boss=False)
        except Exception:
            pass
        self.log("warn", f"★ 记一次闪光：{name}（累计 {self._stat_shinies} 次）")
        return {"ok": True, "stats": self._stat_payload()}

    # ---------- 总状态 ----------
    def state(self) -> dict[str, Any]:
        pad = dict(self.pad.last_status or {"connected": False})
        link = str(pad.get("link") or "")
        pad["serial_port"] = link.split()[-1].strip() if link.startswith("serial") else ""
        # 界面要显示「服务 127.0.0.1:47800」，这两个值不在服务回复里，从客户端补上
        pad["host"] = self.pad.host
        pad["port"] = self.pad.port
        # 板子固件版本（服务回复里嵌在 status 里），界面要显示
        pad["version"] = str((pad.get("status") or {}).get("version") or "")
        eng = self.engine.status()
        err = str(eng.get("error") or "").strip()
        if err and err != self._error_last_text:
            self._error_count += 1
            self._error_last_text = err
        elif not err:
            self._error_last_text = ""
        eng["error_count"] = int(self._error_count)
        eng["boss_shiny_hit"] = bool(getattr(self.engine, "_boss_shiny_hit", False))
        # 运行中的权威身份来自引擎启动时拿到的 profile 快照，而不是前端可改的“当前上阵”选择。
        # 只暴露显示所需字段，供运行页/悬浮窗在小窗或编辑其他宝可梦时仍显示实际执行对象。
        rp = self.engine.profile if isinstance(getattr(self.engine, "profile", None), dict) else {}
        run_profile = ({"id": str(rp.get("id") or ""), "name": str(rp.get("name") or ""),
                        "species": int(rp.get("species") or 0), "seed": str(rp.get("seed") or ""),
                        "preset_name": str(rp.get("preset_name") or "")} if eng.get("running") and rp else None)
        host = self.host.status()
        host["use_lan"] = bool((self.settings.get("host") or {}).get("use_lan"))
        host["running_use_lan"] = (bool(host.get("process_use_lan"))
                                   if host.get("running") else None)
        host["mode_mismatch"] = bool(
            host.get("running") and host.get("running_use_lan") != host["use_lan"])
        with self._debug_lan_lock:
            debug_lan = {
                "running": bool(self._debug_lan_running),
                "phase": str(self._debug_lan_phase or ""),
                "message": str(self._debug_lan_message or ""),
                "elapsed": (round(time.time() - self._debug_lan_started_at, 1)
                            if self._debug_lan_running and self._debug_lan_started_at else 0),
            }
        return {
            "version": APP_VERSION,
            "capture": self._capture_status(),
            "pad": pad,
            "pad_service": self.pad_service.status(),
            "host": host,
            "board": dict(self.board_state or {}),
            "engine": eng,
            "run_profile": run_profile,
            "ocr": {"name": self.engine.my_name,
                    "available": bool(getattr(self.engine.ocr, "available", False)),
                    "error": getattr(self.engine.ocr, "error", "") or ""},
            "labels": len(self.templates.names()),
            "stats": self._stat_payload(),
            "trip_seconds_est": trip_seconds_est(),
            "flash": dict(self._flash),
            "test_mode": _source_test_mode(),
            "mock_hardware": _mock_hardware_mode(),
            "just_updated": dict(self.just_updated),
            "debug_lan": debug_lan,
        }

    def preview(self, width: int = 1100) -> dict[str, Any]:
        return {
            "jpeg": self.capture.jpeg(width=int(width)),
            "signal": self.capture.has_signal(),
            "capture": self.capture.status(),
        }

    # ---------- 观察模式（只读判页，不发按键） ----------
    def observe(self, profile_id: str = "") -> dict[str, Any]:
        """拿当前这一帧判断停在哪一页、下一步该按什么。

        和 engine_start 的区别：这里**不发任何按键、不推进状态**，
        你手动玩游戏，界面上实时显示工具认到的东西。识别对不上就说明要调 ROI。
        """
        if self.engine.running:
            return {"page": "", "label": "状态机在跑", "why": "",
                    "next": "先点「停止」，停止后再用观察模式", "ok": False}
        profile = None
        if profile_id:
            profile = self._profile(profile_id)
        if profile is None:
            profile = self.engine.profile
        t0 = time.time()
        out = self.observer.look(self.capture.frame(), profile)
        out["ms"] = int((time.time() - t0) * 1000)
        out["signal"] = self.capture.has_signal()
        out["ok"] = True
        return out

    # ---------- 采集卡 ----------
    def _apply_capture(self) -> None:
        """把设置页里的采集参数套到 Capture 上（重连采集时生效，不用重启程序）。"""
        cap = self.settings.get("capture") or {}
        mode = str(cap.get("mode") or "virtualcam").lower()
        index = int(cap.get("index", 0))
        backend = str(cap.get("backend", "auto"))
        source = str(cap.get("source", "device"))
        if mode == "virtualcam":
            index, backend, source = 1, "dshow", "device"     # OBS 虚拟摄像头
        elif mode == "card":
            index, backend, source = 0, "msmf", "device"      # 直接读采集卡
        try:
            self.capture.configure(
                index=index, width=int(cap.get("width") or 1920),
                height=int(cap.get("height") or 1080), fps=float(cap.get("fps") or 12),
                backend=backend, source=source,
                window=cap.get("window", "OBS"),
                device_name=cap.get("device_name", "HCL-UC300L"))
        except Exception:  # noqa: BLE001
            pass

    def _capture_boot(self) -> None:
        """后台打开采集卡（DSHOW 2 秒 / MSMF 20 秒），不阻塞接口。"""
        if _mock_hardware_mode():
            self._cap_starting = False
            self.log("info", "源码测试模式：不打开采集卡")
            return
        self._apply_capture()
        try:
            ok = self.capture.start()
            self.log("info" if ok else "error",
                     "采集卡已启动" if ok else f"采集卡没起来：{self.capture.error}")
        finally:
            self._cap_starting = False

    def _capture_status(self) -> dict[str, Any]:
        st = self.capture.status()
        st["starting"] = bool(getattr(self, "_cap_starting", False))
        return st

    def capture_start(self) -> dict[str, Any]:
        if self.capture.running or getattr(self, "_cap_starting", False):
            return self._capture_status()
        self._cap_starting = True
        threading.Thread(target=self._capture_boot, daemon=True, name="capture-start").start()
        return self._capture_status()

    def capture_stop(self) -> dict[str, Any]:
        self.capture.stop()
        self._cap_starting = False
        self.log("info", "采集卡已停止")
        return self._capture_status()

    def capture_restart(self, quiet: bool = False) -> dict[str, Any]:
        """重连采集卡：后台重开设备（MSMF 要 20 秒左右），接口立刻返回。

        quiet=True 供采集看门狗使用：重试过程不逐次写日志，进入无帧和恢复时各提示一次。
        """
        if getattr(self, "_cap_starting", False):
            return self._capture_status()
        self._cap_starting = True

        def run() -> None:
            try:
                self._apply_capture()
                self.capture.stop()
                time.sleep(0.6)
                ok = self.capture.start()
                if not quiet:
                    self.log("info" if ok else "error",
                             "采集卡已重连" if ok else f"重连失败：{self.capture.error}")
            finally:
                self._cap_starting = False

        threading.Thread(target=run, daemon=True, name="capture-restart").start()
        if not quiet:
            self.log("info", "正在重连采集卡（DSHOW 约 2 秒，MSMF 约 20 秒）…")
        return self._capture_status()

    def capture_save(self) -> dict[str, Any]:
        path = self.capture.save("manual")
        return {"path": path}

    def list_windows(self) -> dict[str, Any]:
        """给设置页的「窗口」下拉用：列出现在能抓的窗口。"""
        try:
            from core.wincap import list_windows as _lw
            return {"items": _lw()}
        except Exception as exc:  # noqa: BLE001
            return {"items": [], "error": str(exc)}

    def capture_autodetect(self) -> dict[str, Any]:
        """挨个试设备，挑第一个真有画面的（OBS 虚拟摄像头会作为另一个序号出现）。

        先试 DSHOW（虚拟摄像头只认 DSHOW），再试 MSMF（采集卡通常只有 MSMF 有画面）。
        """
        import cv2 as _cv2

        self.capture.stop()
        time.sleep(0.8)

        def probe(index: int, api, seconds: float) -> float:
            cap = None
            try:
                cap = _cv2.VideoCapture(index, api)
                if not cap.isOpened():
                    return 0.0
                best, t0 = 0.0, time.time()
                while time.time() - t0 < seconds:
                    ok, frame = cap.read()
                    if ok and frame is not None:
                        m, s = float(frame.mean()), float(frame.std())
                        score = max(m, s * 2)      # 暗场景靠起伏识别，纯黑靠亮度
                        best = max(best, score)
                return best
            except Exception:  # noqa: BLE001
                return 0.0
            finally:
                if cap is not None:
                    cap.release()

        self.log("info", "自动找设备：先试 DSHOW 0-5…")
        hits = [(probe(i, _cv2.CAP_DSHOW, 1.2), i, "dshow") for i in range(6)]
        hits = [h for h in hits if h[0] >= 8]
        if not hits:
            self.log("info", "DSHOW 没有画面，再试 MSMF（采集卡通常要 20 秒打开）…")
            hits = [(probe(i, _cv2.CAP_MSMF, 2.0), i, "msmf") for i in range(2)]
            hits = [h for h in hits if h[0] >= 8]
        hits.sort(reverse=True)
        if not hits:
            self.log("warn", "没找到能出画面的设备（摄像头都被占用，或者没有画面）")
            self.capture_restart()
            return {"ok": False, "rows": []}
        mean, index, backend = hits[0]
        self.log("info", f"找到设备 {index}（{backend.upper()}，亮度 {mean:.0f}），已切过去")
        self.settings = settings_mod.save({"capture": {"index": index, "backend": backend, "mode": "custom"}})
        self.capture_restart()
        return {"ok": True, "index": index, "backend": backend.upper(), "mean": round(mean, 1)}

    def capture_probe(self) -> dict[str, Any]:
        """把 0-3 号设备挨个开一遍，看哪个真的能出画面。

        采集卡被 OBS 占着时这里会显示「打开成功但没有画面」，
        开了 OBS 虚拟摄像头的话它会作为另一个序号出现在结果里。
        """
        import cv2 as _cv2

        self.capture.stop()
        time.sleep(0.8)
        rows: list[dict[str, Any]] = []
        for index in range(4):
            for name, api in (("DSHOW", _cv2.CAP_DSHOW), ("MSMF", _cv2.CAP_MSMF)):
                cap = None
                try:
                    cap = _cv2.VideoCapture(index, api)
                    if not cap.isOpened():
                        rows.append({"index": index, "backend": name, "state": "打不开"})
                        continue
                    w = int(cap.get(_cv2.CAP_PROP_FRAME_WIDTH) or 0)
                    h = int(cap.get(_cv2.CAP_PROP_FRAME_HEIGHT) or 0)
                    ok, mean, std = False, 0.0, 0.0
                    for _ in range(12):
                        got, frame = cap.read()
                        if got and frame is not None:
                            ok = True
                            mean, std = float(frame.mean()), float(frame.std())
                            break
                        time.sleep(0.15)
                    # 能读帧 ≠ 有画面：纯黑且没有起伏才算没信号（暗场景不算）
                    state = ("有画面" if (mean >= 4.0 or std >= 8.0) else "黑帧（没信号）") if ok else "打开成功但无画面"
                    rows.append({
                        "index": index, "backend": name, "state": state,
                        "size": f"{w}x{h}",
                        "mean": round(mean, 1) if ok else None,
                    })
                except Exception as exc:  # noqa: BLE001
                    rows.append({"index": index, "backend": name, "state": f"异常 {exc}"})
                finally:
                    if cap is not None:
                        try:
                            cap.release()
                        except Exception:  # noqa: BLE001
                            pass
        good = [r for r in rows if r["state"] == "有画面"]
        if good:
            desc = "、".join("%s/%s(%s)" % (r["index"], r["backend"], r.get("size", "")) for r in good)
            self.log("info", "设备探测：可用 " + desc)
        else:
            desc = ""
            self.log("warn", "设备探测：0-3 号都没有画面，检查是否被 OBS 占用或 NS 未输出")
        return {"rows": rows, "good": good}

    # ---------- 手柄 ----------
    def _pad_online(self) -> bool:
        return bool((self.pad.last_status or {}).get("connected"))

    def _pad_serial(self) -> str:
        """手柄服务占着哪个串口（= 手柄板）。服务没报就退回设置里手填的值。

        两块板全靠这个认领：开房板绝不能和它撞同一个 COM。
        """
        link = str((self.pad.last_status or {}).get("link") or "")
        if link.startswith("serial"):
            return link.split()[-1].strip()
        return str((self.settings.get("pad") or {}).get("serial_port") or "").strip()

    def pad_status(self) -> dict[str, Any]:
        result = self.pad.safe_status()
        link = str(result.get("link") or "")
        # serial COM5 / bluetooth —— 前端据此显示手柄插在哪块板上
        result["serial_port"] = link.split()[-1].strip() if link.startswith("serial") else ""
        result["link"] = link
        return result

    def pad_connect(self) -> dict[str, Any]:
        """重新连接：先确认服务在，再让服务去找板子（后台执行，不卡界面）。"""
        if not self.pad.port_open():
            self.log("error", "手柄服务没开，先点「启动服务」")
            return {"ok": False, "error": "手柄服务没开（127.0.0.1:47800）"}
        threading.Thread(target=self._pad_ensure_board, daemon=True, name="pad-connect").start()
        self.pad_status()
        return {"ok": True, "note": "正在连板子，几秒后看「控制」灯"}

    def pad_service_start(self) -> dict[str, Any]:
        """手动拉起手柄服务（pokeldn.pad.service），然后自动去连板子。"""
        if _mock_hardware_mode():
            return {"ok": True, "test_mode": True, "note": "源码测试模式：不启动真实手柄服务"}
        ok, note = self.pad_service.start()
        if not ok:
            self.log("error", f"手柄服务启动失败：{note}")
            return {"ok": False, "error": note, **self.pad_service.status()}
        self.log("info", note or "手柄服务已启动")
        threading.Thread(target=self._pad_connect_soon, daemon=True).start()
        return {"ok": True, "note": note, **self.pad_service.status()}

    def pad_service_stop(self) -> dict[str, Any]:
        if _mock_hardware_mode():
            return {"ok": True, "test_mode": True, "note": "源码测试模式：不停止真实手柄服务"}
        self.pad.close()
        self.pad_service.stop()
        self.log("info", "手柄服务已停止")
        return self.pad_service.status()

    def debug_recover(self) -> dict[str, Any]:
        """调试：立即执行一遍「退出游戏 → 重开 → 按 A 直到存档提示」。"""
        if self.engine.running:
            return {"ok": False, "error": "任务在跑，先停止再试"}
        if getattr(self, "_debug_lan_running", False):
            return {"ok": False, "error": "“退出重开并开启局域网”调试正在执行；先再次点击它停止"}
        if getattr(self.engine, "_safety_stop", False) or getattr(self.engine, "_boss_shiny_hit", False):
            message = "已经触发神兽安全停手，禁止执行调试恢复；请先人工处理游戏画面"
            self.log("warn", f"【铁律】拒绝调试恢复：{message}")
            return {"ok": False, "error": message}
        if getattr(self, "_debug_recovering", False):
            return {"ok": False, "error": "上一次调试还在执行，等它结束"}
        self._debug_recovering = True
        def run() -> None:
            was_alive = self.engine._alive.is_set()
            dry, step = self.engine._dry_run, self.engine._single_step
            try:
                # 调试是真实操作：强制关掉演练/单步，否则只打日志不按键
                if dry or step:
                    self.log("warn", "调试恢复：已临时关闭演练/单步，执行真实按键")
                self.engine._dry_run = False
                self.engine._single_step = False
                self.engine._alive.set()
                # 旧调试只做退出重开、保留原“回到洞口提示”的行为，不擅自改 LAN 模式。
                ok = self.engine._recover_game(force=True, enable_lan=False)
                self.log("info" if ok else "warn",
                         "调试恢复：" + ("完成，已回到洞里" if ok else "没走完（看上面的日志）"))
            except Exception as exc:  # noqa: BLE001
                self.log("error", f"调试恢复中断：{exc}")
            finally:
                self.engine._dry_run, self.engine._single_step = dry, step
                if not was_alive:
                    self.engine._alive.clear()
                self.engine.state = "空闲"
                self._debug_recovering = False
        threading.Thread(target=run, daemon=True, name="debug-recover").start()
        return {"ok": True, "note": "开始执行：HOME → 关闭游戏 → 重开 → 每 3 秒 A 直到存档提示"}

    def _set_debug_lan_phase(self, phase: str, message: str = "") -> None:
        with self._debug_lan_lock:
            self._debug_lan_phase = str(phase or "")
            self._debug_lan_message = str(message or "")

    def debug_lan_start(self) -> dict[str, Any]:
        """调试：退出重开→21-1→自动开启局域网→回21-1→进匹配页，不选挑战方式。"""
        if self.engine.running:
            return {"ok": False, "error": "任务在跑，请先停止再开始调试"}
        if getattr(self.engine, "_safety_stop", False) or getattr(self.engine, "_boss_shiny_hit", False):
            message = "已经触发神兽安全停手，禁止执行调试重开/局域网流程；请先人工处理游戏画面"
            self.log("warn", f"【铁律】拒绝调试：{message}")
            return {"ok": False, "error": message}
        if getattr(self, "_debug_recovering", False):
            return {"ok": False, "error": "旧的调试恢复仍在执行，先等它结束"}
        with self._debug_lan_lock:
            if self._debug_lan_running:
                return {"ok": False, "error": "调试流程已经在执行；再次点击按钮可停止"}
            self._debug_lan_running = True
            self._debug_lan_phase = "starting"
            self._debug_lan_message = "准备退出重开并开启局域网…"
            self._debug_lan_started_at = time.time()
        self._debug_lan_cancel.clear()
        self.log("info", "【调试】已收到启动：不依赖当前页面，直接强制退出重开并自动开启本地局域网（再按一次按钮立即停止）")

        def run() -> None:
            was_alive = self.engine._alive.is_set()
            dry, step = self.engine._dry_run, self.engine._single_step
            ok = False
            cancelled = False
            try:
                self._set_debug_lan_phase("running", "正在强制退出重开并等待21-1，随后开启局域网…")
                if dry or step:
                    self.log("warn", "【调试】已临时关闭演练/单步，执行真实按键")
                self.engine._dry_run = False
                self.engine._single_step = False
                self.engine._finish_requested = False
                self.engine._paused.clear()
                self.engine._gate.set()
                self.engine._user_stop_requested = False
                # 与 debug_lan_cancel 共用同一把锁：要么先放行运行、随后取消会清 _alive；
                # 要么取消先发生，这里看清事件后直接退出，绝不把已取消的流程又放起来。
                with self._debug_lan_lock:
                    if self._debug_lan_cancel.is_set():
                        cancelled = True
                        return
                    self.engine._alive.set()
                ok = self.engine.debug_restart_enable_lan_and_enter_match()
                if self._debug_lan_cancel.is_set():
                    cancelled = True
                    ok = False
                elif ok:
                    self._set_debug_lan_phase("done", "已完成：已开启局域网并进入匹配页（未选择挑战方式）")
                    self.log("info", "【调试】流程完成：本地局域网已开启，已进入匹配页，按约定未点击「大家一起挑战」")
                else:
                    self._set_debug_lan_phase("failed", str(self.engine.last_error or "调试流程失败"))
                    self.log("error", f"【调试】流程失败：{self.engine.last_error or '看上面的日志'}")
            except StopRequested:
                cancelled = bool(self._debug_lan_cancel.is_set())
                if cancelled:
                    self._set_debug_lan_phase("cancelled", "已按用户操作停止整个调试流程")
                    self.log("info", "【调试】收到再次点击：已立即停止整个自动化步骤（当前按键已松开）")
                else:
                    self._set_debug_lan_phase("failed", "调试流程被停止条件中止")
                    self.log("warn", "【调试】被停止条件中止")
            except Exception as exc:  # noqa: BLE001
                self.engine.last_error = str(exc)
                self._set_debug_lan_phase("failed", str(exc))
                self.log("error", f"【调试】异常中断：{exc}")
            finally:
                self.engine._dry_run, self.engine._single_step = dry, step
                if not was_alive:
                    self.engine._alive.clear()
                self.engine._gate.set()
                self.engine.state = "空闲"
                with self._debug_lan_lock:
                    self._debug_lan_running = False
                    self._debug_lan_started_at = 0.0
                    if cancelled:
                        self._debug_lan_phase = "cancelled"

        threading.Thread(target=run, daemon=True, name="debug-lan").start()
        return {
            "ok": True,
            "note": "开始：不识别当前页面，直接 HOME→X→A 关闭并重开→等待21-1→开启局域网→回21-1→进匹配页（不点大家一起挑战）；再次点击按钮可停止",
        }

    def debug_lan_cancel(self) -> dict[str, Any]:
        """再次点击调试按钮：立即停止整个退出重开/开启局域网流程。"""
        with self._debug_lan_lock:
            if not self._debug_lan_running:
                return {"ok": False, "error": "当前没有正在执行的调试流程"}
            first = not self._debug_lan_cancel.is_set()
            self._debug_lan_cancel.set()
            self._debug_lan_phase = "cancelling"
            self._debug_lan_message = "正在安全松开当前按键并立即停止…"
            self._debug_lan_started_at = 0.0
            # engine._check 在每次等待/下一次按键前检查 _alive；清掉后会抛 StopRequested。
            self.engine._alive.clear()
        self.engine._gate.set()
        if first:
            self.log("warn", "【调试】再次点击：立即停止整个自动化步骤，正在松开当前按键")
        return {"ok": True, "note": "已请求立即停止；当前按键会先安全松开，然后不再执行后续步骤"}

    def pad_diagnose(self) -> dict[str, Any]:
        """手柄自检：告诉用户"可能发生了什么、该点哪里"。"""
        svc = self.pad_service.status()
        try:
            st = self.pad.call("status", timeout=15)
        except Exception as exc:  # noqa: BLE001
            st = {"ok": False, "error": str(exc)}
        board = st.get("status") or {}
        connected = bool(st.get("connected"))
        link = str(st.get("link") or "")
        version = str(board.get("version") or "")
        mounted = bool(board.get("mounted"))
        hints: list[str] = []
        if not svc.get("port_open") and not svc.get("running"):
            hints.append("手柄服务没在监听 47800：点 ⚙ → 重启手柄服务")
        if not connected:
            hints.append("板子没连上：确认板子通电、在电脑蓝牙范围内；点 ⚙ → 重启板子（软），"
                         "还不行就拔插板子")
        else:
            if not mounted:
                hints.append("板子已连上，但没被主机认成手柄：检查 USB 线是否插在 NS 底座、"
                             "板子是否由稳定的 5V 供电")
            if version:
                hints.append(f"板子固件 {version}：如果没刷过本工具的 USB 补丁，"
                             "插拔底座后按键可能失效（USB 变聋）；"
                             "先点 ⚙ → 重启板子（软），仍无效就拔插板子或刷补丁固件"
                             "（tools\\固件补丁-USB看门狗.md）")
        if not hints:
            hints.append("手柄链路正常；插拔 NS 底座后若按键失效，点 ⚙ → 重启板子（软）")
        for h in hints:
            self.log("warn" if (not connected or not mounted) else "info", f"手柄自检：{h}")
        return {"ok": True, "connected": connected, "link": link, "version": version,
                "mounted": mounted, "writes": board.get("writes"), "hints": hints}

    def pad_axis(self, side: str, x: float, y: float) -> dict[str, Any]:
        """推摇杆：side=left/right，x/y 取 -1~1（上/右为正）；松手传 0,0 回中。"""
        sx = max(-1.0, min(1.0, float(x)))
        sy = max(-1.0, min(1.0, float(y)))
        left = (sx, sy) if side != "right" else (0.0, 0.0)
        right = (sx, sy) if side == "right" else (0.0, 0.0)
        if not self.pad.connected:
            return {"ok": False, "error": "手柄服务没连上"}
        try:
            self.pad.call("send", report=build_report("", left=left, right=right), timeout=3)
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": str(exc)}
        return {"ok": True, "left": list(left), "right": list(right)}

    def seed_pool(self, seed: str) -> dict[str, Any]:
        """seed → 本趟 3 只租借 + 路上可能遇到的宝可梦（调 pokeldn 的 lair 解析）。"""
        import re
        import sys as _sys
        from core import settings as _settings
        raw = str(seed or "").strip().lower()
        if raw.startswith("0x"):
            raw = raw[2:]
        if not re.fullmatch(r"[0-9a-f]{1,16}", raw):
            return {"ok": False, "error": "seed 需要 1~16 位十六进制"}
        value = int(raw, 16)
        try:
            repo = str(_settings.repo_path(self.settings))
            if repo not in _sys.path:
                _sys.path.insert(0, repo)
            from pokeldn.swsh import lair
            offer, encounters = lair.adventure(value)
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": f"解析失败：{exc}"}
        return {"ok": True, "seed": f"{value:016X}",
                "rentals": [int(r[0]) for r in offer[:3]],
                "encounters": [int(r[0]) for r in encounters]}

    def board_ports(self) -> dict[str, Any]:
        """列串口 + 默认镜像，给「烧录固件」用。"""
        from core import flasher
        default = paths.vendor_dir() / "gui" / "firmware-backup" / "pokeldn-pad-s3.bin"
        return {"ports": flasher.list_ports_info(), "esp": flasher.esp_ports(),
                "default_image": str(default), "image_exists": default.is_file()}

    def board_flash(self, image: str = "", port: str = "") -> dict[str, Any]:
        """后台烧录控制器固件。烧之前先停手柄服务（串口会被独占），烧完再拉起来。"""
        if self._flash.get("running"):
            return {"ok": False, "error": "已经在烧录了", **self._flash}
        from core import flasher
        default = paths.vendor_dir() / "gui" / "firmware-backup" / "pokeldn-pad-s3.bin"
        img = Path(str(image).strip()) if str(image or "").strip() else default
        ports = flasher.esp_ports()
        target = str(port or "").strip() or (ports[0] if ports else "")
        if not target:
            return {"ok": False, "error": "没找到 ESP32 串口：确认板子用 USB 线连到电脑"}
        if not img.is_file():
            return {"ok": False, "error": f"镜像不存在：{img}"}
        self._flash = {"running": True, "port": target, "image": str(img),
                       "progress": "准备中…", "ok": None, "error": "", "done": False}

        def run() -> None:
            try:
                self.log("warn", f"开始烧录：{img.name} → {target}（中途会停手柄服务）")
                try:
                    self.pad.call("download", timeout=8)
                    self.log("info", "已让板子进入下载模式")
                except Exception as exc:  # noqa: BLE001
                    self.log("warn", f"没能在蓝牙上让板子进下载模式（{exc}），直接试 esptool；"
                                     "连不上就按住 BOOT 再点 RST")
                time.sleep(2.0)
                self.pad_service.stop()
                time.sleep(0.8)

                def line(text: str) -> None:
                    self._flash["progress"] = text[:160]
                    self.log("host", f"[flash] {text}")

                info = flasher.chip_info(target, line)
                chip = info.get("chip") or "未知"
                self.log("info", f"检测到芯片：{chip}")
                if chip and "ESP32-S3" not in chip.upper() and "ESP32S3" not in chip.upper():
                    self.log("warn", f"注意：镜像是给 ESP32-S3 的，当前芯片是 {chip}")
                r = flasher.flash_image(target, img, line)
                self._flash.update({"done": True, "ok": r["ok"], "error": r.get("error") or "",
                                    "progress": "完成" if r["ok"] else "失败"})
                if r["ok"]:
                    self.log("info", "固件烧录完成；等板子重启后点「重启手柄服务」")
                else:
                    self.log("error", f"烧录失败：{r.get('error') or '看下面的输出'}")
            except Exception as exc:  # noqa: BLE001
                self._flash.update({"done": True, "ok": False, "error": str(exc), "progress": "失败"})
                self.log("error", f"烧录异常：{exc}")
            finally:
                self._flash["running"] = False
                try:
                    self.pad_service.start()
                except Exception:  # noqa: BLE001
                    pass

        threading.Thread(target=run, daemon=True, name="board-flash").start()
        return {"ok": True, "port": target, "image": str(img)}

    def board_soft_reset(self) -> dict[str, Any]:
        """真·重启板子：让固件进下载模式（download 命令）→ esptool 硬复位回固件。

        固件里 `pad_enter_loader()` 会把 PHY 还给 USB Serial/JTAG 并复位进 ROM loader，
        这时 esptool 能连上；再用一次 chip-id + hard_reset 就回到正常固件。
        USB"变聋"时这一步能救回来，而且不依赖新固件。
        """
        from core import flasher
        ports = flasher.esp_ports()
        port = ports[0] if ports else "COM5"
        entered = False
        try:
            self.pad.call("download", timeout=8)
            entered = True
            self.log("info", "已让板子进入下载模式，准备硬复位回固件…")
        except Exception as exc:  # noqa: BLE001
            self.log("warn", f"没能在蓝牙上让板子进下载模式：{exc}；直接试 esptool 硬复位")
        time.sleep(2.0)
        try:
            self.pad_service.stop()
        except Exception:  # noqa: BLE001
            pass
        time.sleep(0.8)
        info = flasher.chip_info(port)
        if info.get("ok"):
            self.log("info", f"板子已复位：{info.get('chip')}（固件会重新启动）")
            result = {"ok": True, "chip": info.get("chip"), "port": port, "entered_loader": entered}
        else:
            self.log("error", "esptool 也连不上板子：按住 BOOT 再点一下 RST（或重插 USB）后重试")
            result = {"ok": False, "error": "esptool 连不上，可能要在板子上按 BOOT+RST", "port": port}
        try:
            self.pad_service.start()
        except Exception:  # noqa: BLE001
            pass
        time.sleep(1.0)
        return result

    @staticmethod
    def _ps(script: str, timeout: int = 30) -> str:
        import subprocess
        try:
            out = subprocess.run(
                ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command",
                 "[Console]::OutputEncoding=[System.Text.Encoding]::UTF8; " + script],
                capture_output=True, text=True, timeout=timeout,
                encoding="utf-8", errors="replace",
            )
            return (out.stdout or "").strip()
        except Exception as exc:  # noqa: BLE001
            return "ERR:" + str(exc)

    def bluetooth_info(self) -> dict[str, Any]:
        """当前蓝牙适配器 + 已连接的蓝牙外设（给「重启蓝牙」前提示用）。"""
        script = (
            "$out=@();"
            "Get-PnpDevice -Class Bluetooth -ErrorAction SilentlyContinue | "
            "Where-Object { $_.Status -eq 'OK' } | ForEach-Object { "
            "$out += [pscustomobject]@{name=$_.FriendlyName; id=$_.InstanceId} };"
            "$out | ConvertTo-Json -Compress"
        )
        raw = self._ps(script, 25)
        items = []
        try:
            import json as _json
            data = _json.loads(raw) if raw.startswith("[") else ([_json.loads(raw)] if raw.startswith("{") else [])
            items = data if isinstance(data, list) else [data]
        except Exception:  # noqa: BLE001
            items = []
        radios, devices = [], []
        for it in items:
            name = str(it.get("name") or "")
            iid = str(it.get("id") or "")
            if not name:
                continue
            low = name.lower()
            sys_words = ("enumerator", "profile", "service", "transport", "rfcomm", "gatt",
                         "枚举", "服务", "配置文件", "设备信息", "通用", "适配器")
            if any(w in low or w in name for w in sys_words):
                continue
            if "adapter" in low or "radio" in low or "适配器" in name or "蓝牙" in name:
                radios.append({"name": name, "id": iid})
            else:
                devices.append({"name": name, "id": iid})
        # 去重（同一个外设会有多条）
        seen = set()
        uniq = []
        for d in devices:
            key = d["name"].split(" Avrcp")[0]
            if key in seen:
                continue
            seen.add(key)
            uniq.append({"name": key, "id": d["id"]})
        return {"ok": True, "radios": radios, "devices": uniq}

    def bluetooth_restart(self) -> dict[str, Any]:
        """只重启 Windows 蓝牙服务，绝不 Disable/Enable-PnpDevice。

        旧实现会批量禁用蓝牙类 PnP 设备，再尝试启用；只要其中一步失败，
        适配器就会停留在“已禁用”，系统里蓝牙直接消失。这里改成只重启
        bthserv，适配器句柄和驱动状态都不动。
        """
        import subprocess
        ps1 = paths.logs_dir() / "bt_service_restart.ps1"
        try:
            ps1.parent.mkdir(parents=True, exist_ok=True)
            ps1.write_text(
                "$ErrorActionPreference='Stop'\r\n" +
                "Restart-Service -Name bthserv -Force\r\n" +
                "Start-Sleep -Seconds 2\r\n" +
                "Get-Service bthserv | Select-Object -ExpandProperty Status\r\n",
                encoding="utf-8",
            )
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": f"写脚本失败：{exc}"}
        launcher = (
            "$p = Start-Process powershell -Verb RunAs -PassThru -Wait "
            "-ArgumentList '-NoProfile','-ExecutionPolicy','Bypass','-File','" + str(ps1) + "'; "
            "exit $p.ExitCode"
        )
        try:
            proc = subprocess.run(
                ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", launcher],
                capture_output=True, text=True, timeout=60,
                encoding="utf-8", errors="replace",
            )
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": f"重启蓝牙服务失败：{exc}"}
        if proc.returncode != 0:
            return {"ok": False, "error": "重启蓝牙服务被取消，或没有管理员权限（会弹 UAC 确认）"}
        self.log("info", "蓝牙服务已重启（未改动适配器）")
        return {"ok": True, "service": "bthserv", "note": "只重启服务，不会禁用蓝牙适配器"}

    def lan_firewall_probe(self) -> dict[str, Any]:
        """只读检查局域网开房防火墙；不会申请管理员权限、不会改规则。"""
        program = settings_mod.python_exe(self.settings)
        return lan_firewall_mod.probe(program)

    def lan_firewall_ensure(self) -> dict[str, Any]:
        """只在用户主动选择「本地局域网开房」后调用：需要时才弹一次 UAC 放行。

        已经放行（或当前进程本来就是管理员）时不会弹 UAC。阻止规则只停用不删除，允许规则
        只针对本次开房实际使用的 Python、只开放局域网 UDP 端口，详见 core/lan_firewall.py。
        """
        program = settings_mod.python_exe(self.settings)
        with self._lan_fw_lock:
            result = lan_firewall_mod.ensure(program, paths.logs_dir())
            if result.get("already"):
                self.log("info", "局域网开房权限检查：已放行，无需管理员权限")
            elif result.get("ok"):
                disabled = int(result.get("disabled_rules") or 0)
                self.log("info", f"局域网开房权限已放行；停用了 {disabled} 条入站阻止规则")
            else:
                self.log("warn", f"局域网开房权限未设置成功：{result.get('error') or '授权未完成'}")
            return result

    @staticmethod
    def _lan_ipv4_rows() -> list[dict[str, Any]]:
        """本机正在使用的 IPv4 地址（含 VPN/虚拟网卡），只读，用于解释“收不到广播”。"""
        try:
            import psutil
            rows: list[dict[str, Any]] = []
            stats = psutil.net_if_stats()
            for name, addrs in psutil.net_if_addrs().items():
                st = stats.get(name)
                if st is not None and not st.isup:
                    continue
                for a in addrs:
                    try:
                        is_v4 = int(getattr(a, "family", -1)) == int(socket.AF_INET)
                    except (TypeError, ValueError):
                        is_v4 = False
                    if not is_v4:
                        continue
                    addr = str(getattr(a, "address", "") or "")
                    if not addr or addr.startswith(("127.", "169.254.")):
                        continue
                    rows.append({"interface": name, "address": addr,
                                 "netmask": str(getattr(a, "netmask", "") or "")})
            return rows
        except Exception:  # noqa: BLE001 - 诊断失败不能影响主流程
            return []

    @staticmethod
    def _lan_udp_listening(pid: int, port: int = 30000) -> bool:
        """开房进程是否真的在监听 UDP 30000。只读本进程信息，不做任何改动。"""
        try:
            import psutil
            proc = psutil.Process(int(pid))
            for conn in proc.net_connections(kind="udp"):
                laddr = getattr(conn, "laddr", None)
                if laddr is not None and int(getattr(laddr, "port", 0) or 0) == int(port):
                    return True
        except Exception:  # noqa: BLE001
            return False
        return False

    @staticmethod
    def _lan_nintendo_peers() -> list[dict[str, str]]:
        """只读 ARP 邻居，看看同一局域网里有没有 Nintendo 设备（通常是 Switch）。

        这不能证明 Switch 已进入本地模式，但能区分“Switch 不在同一局域网”和“在同一
        局域网却没有开始广播/搜索”这两种完全不同的连接失败。
        """
        try:
            out = subprocess.run(
                ["arp", "-a"], capture_output=True, text=True, timeout=6,
                encoding="utf-8", errors="replace",
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            text = out.stdout or ""
        except Exception:  # noqa: BLE001
            return []
        ouis = {
            "00:1B:EA", "00:22:AA", "00:23:CC", "00:24:44", "00:26:59", "00:27:09",
            "00:2D:9B", "00:9A:CD", "34:AF:2C", "40:F4:07", "58:2F:40", "5C:52:1E",
            "78:A2:A0", "7C:BB:8A", "8C:56:C5", "98:B6:E9", "A4:5C:27", "B8:AE:6E",
            "CC:9E:00", "D0:55:09",
        }
        peers: list[dict[str, str]] = []
        seen: set[str] = set()
        for line in text.splitlines():
            m = re.search(r"(\d{1,3}(?:\.\d{1,3}){3})\s+"
                          r"([0-9A-Fa-f]{2}(?:-[0-9A-Fa-f]{2}){5})", line)
            if not m:
                continue
            ip = m.group(1)
            mac = m.group(2).upper().replace("-", ":")
            if mac[:8] not in ouis or ip in seen:
                continue
            seen.add(ip)
            peers.append({"ip": ip, "mac": mac})
        return peers

    def lan_diagnostics(self) -> dict[str, Any]:
        """只读检查本地局域网开房：权限、实际进程方式、UDP 监听和 Switch 广播阶段。

        不申请管理员权限，不启动/停止任何进程。界面只在用户点「检查连接」时调用。
        """
        program = settings_mod.python_exe(self.settings)
        fw = lan_firewall_mod.probe(program)
        host = self.host.status()
        host["use_lan"] = bool((self.settings.get("host") or {}).get("use_lan"))
        host["running_use_lan"] = (bool(host.get("process_use_lan"))
                                   if host.get("running") else None)
        host["mode_mismatch"] = bool(
            host.get("running") and host.get("running_use_lan") != host["use_lan"])
        proc_lan = host.get("running_use_lan")
        stage = str(host.get("lan_stage") or "")
        listening = False
        if host.get("running") and host.get("pid"):
            listening = self._lan_udp_listening(int(host["pid"]), 30000)
        ips = self._lan_ipv4_rows()
        nintendo = self._lan_nintendo_peers()
        warnings: list[str] = []
        steps = [
            "Switch 打开《宝可梦 剑／盾》，进入游戏内「设置」界面",
            "同时按 L + R + 按下左摇杆（左摇杆向下按），开启本地功能",
            "回到「极巨大冒险」联机界面，让 Switch 开始搜索并等待连接",
            "电脑和 Switch 连接同一局域网；关闭 VPN、访客网络和 AP 隔离",
        ]
        if host["use_lan"]:
            if not fw.get("ready"):
                warnings.append("Windows 防火墙还没有放行本地局域网开房；请点右侧「申请授权」。")
            if not host.get("running"):
                if stage == "no_browse":
                    warnings.append("开房进程等不到 Switch 的局域网广播，已经退出；请确认 Switch 已开启本地功能并进入「极巨大冒险」联机界面，电脑与 Switch 在同一局域网。")
                elif str(host.get("error") or "").strip():
                    warnings.append("上次开房进程错误：" + str(host.get("error")).strip())
                else:
                    warnings.append("开房进程还没启动；点「开始刷」或「按当前方式开房」后会自动启动。")
            else:
                if proc_lan is False:
                    warnings.append("当前运行的是板子方式的旧房间，不是本地局域网开房；请关闭房间后重新开房。")
                elif not host.get("lan_broadcast_seen"):
                    if nintendo:
                        names = "、".join(p["ip"] for p in nintendo)
                        warnings.append(f"同一局域网已发现 Nintendo 设备（{names}），但还没收到 Switch 的局域网广播；请确认 Switch 已进入《宝可梦 剑／盾》的本地模式并进入「极巨大冒险」联机界面开始搜索（只连上 Wi-Fi 还不够）。")
                    else:
                        warnings.append("还没收到 Switch 的局域网广播；请确认 Switch 已开启本地功能（游戏「设置」界面同时按 L + R + 按下左摇杆）并进入「极巨大冒险」联机界面开始搜索。")
                elif not host.get("lan_connected"):
                    warnings.append("已经收到 Switch 的局域网广播，但还没接入房间；请稍等，若一直停住请检查 Switch 画面和网络。")
                if not listening:
                    warnings.append("开房进程没有监听 UDP 30000；请关闭房间后重新开房。")
            if len(ips) > 1:
                warnings.append("检测到多个 IPv4 地址（可能启用了 VPN/虚拟网卡）；如果仍收不到 Switch 广播，请暂时关闭 VPN 或确认设备在同一局域网。")
        return {"ok": True, "firewall": fw, "host": host,
                "engine": {"running": bool(getattr(getattr(self, "engine", None), "running", False))},
                "configured_use_lan": bool(host["use_lan"]), "host_process_use_lan": proc_lan,
                "listening": listening, "udp_port": 30000, "ips": ips,
                "nintendo_peers": nintendo,
                "warnings": warnings, "switch_steps": steps}

    def pad_service_logs(self, count: int = 60) -> list[str]:
        return self.pad_service.logs(int(count))

    def pad_tap(self, buttons: str = "A", ms: int = 90) -> dict[str, Any]:
        try:
            self.pad.tap(buttons, int(ms))
            self.log("act", f"手动按键 {buttons}")
            return {"ok": True}
        except Exception as exc:  # noqa: BLE001 - 手动按键失败要回显
            self.log("error", f"手动按键失败：{exc}")
            return {"ok": False, "error": str(exc)}

    # ---------- 开房 ----------
    def host_check(self) -> dict[str, Any]:
        out = self.host.check_runtime(self.settings)
        # 两块板：开房板走串口，手柄板插 NS 走蓝牙。这里和真正启动用的是同一套判断。
        boards = self.host.check_boards(self.settings, self._pad_serial(), self._pad_online())
        out["boards_ok"] = boards["ok"]
        out["boards_error"] = boards["error"]
        out["boards_warn"] = boards.get("warn", "")
        out["pad_port"] = self._pad_serial()
        out["radio"] = self.host.radio_port(self.settings.get("host") or {})
        if boards["ok"]:
            return out
        # 环境检查只当做体检，板子的问题不盖掉依赖错误，但要让界面能看到
        out.setdefault("error", "")
        if not out["error"]:
            out["error"] = boards["error"]
        return out

    def host_probe(self) -> dict[str, Any]:
        """板子诊断：两块板各司其职——一块给手柄，一块给开房，别撞同一个串口。"""
        pad_port = self._pad_serial()
        info = self.host.probe_ports(pad_port)
        ports = info.get("ports") or []
        boards = [p for p in ports if p.get("is_board")]
        # 手柄服务报的串口就是事实：即使它没出现在串口表里（被独占/没枚举出来）也按它算
        pad_dev = pad_port or next((p["device"] for p in boards if p.get("role") == "pad"), "")
        rows = []
        for p in boards:
            q = dict(p)
            q["role"] = "pad" if (pad_dev and p["device"].upper() == pad_dev.upper()) else "free"
            rows.append(q)
        free = [p for p in rows if p["role"] == "free"]
        radio = self.host.radio_port(self.settings.get("host") or {})
        free_names = "、".join(p["device"] for p in free)
        hint = ""
        if not ports:
            hint = info.get("error") or "没检测到任何串口"
        elif not boards:
            hint = "没找到 ESP32 板子（VID 303A）。检查数据线，或换一根能传数据的线。"
        elif pad_dev and radio and radio == pad_dev.upper():
            hint = f"「开房板串口」填的是手柄板 {radio}，改填空闲那块（{free_names or '现在没有'}）。"
        elif pad_dev and radio and radio in [p["device"].upper() for p in free]:
            hint = f"两块板已分开：开房板 {radio}，手柄板 {pad_dev}。"
        elif pad_dev and not free:
            hint = f"手柄板 {pad_dev} 在；还缺一块开房板，再插一块烧无线固件的。"
        elif pad_dev and not radio:
            hint = f"手柄板 {pad_dev}；「开房板串口」请填空闲那块：{free_names}"
        elif pad_dev:
            hint = f"手柄板 {pad_dev}；填的 {radio} 现在没插上，检查一下线。"
        elif len(boards) == 1:
            bluetooth = str((self.pad.last_status or {}).get("link") or "") == "bluetooth"
            hint = (f"只找到 {boards[0]['device']}，可以填进「开房板串口」"
                    + ("（手柄走蓝牙，不占串口，这块就是开房板）" if bluetooth
                       else "（手柄那边暂时没认领板子）"))
        else:
            hint = f"{len(boards)} 块板都空闲，「开房板串口」填空闲那块：{free_names}"
        # 开房板如果不是 S3 原生 USB 口（而是 CH340/CH9102 桥），手柄服务每次重连都会先把它当
        # 手柄板试开一次；打开串口会复位板子，正在跑的开房会当场断线。S3 原生口（303a:1001）被
        # 手柄服务的候选列表排除，没这个问题。
        picked = next((p for p in rows if radio and p["device"].upper() == radio.upper()), None)
        if picked and not picked.get("native_s3"):
            hint += "　这个口是桥接芯片（不是 S3 原生 USB），手柄服务重连时会先试开它、把板子复位——先连上手柄再开房。"
        self.log("info", f"板子诊断：{len(ports)} 个串口，{len(boards)} 块像板子" + (f"；{hint}" if hint else ""))
        return {"ok": True, **info, "boards": rows, "free_boards": free,
                "pad_port": pad_port, "pad_link": str((self.pad.last_status or {}).get("link") or ""),
                "pad_connected": bool((self.pad.last_status or {}).get("connected")),
                "radio": radio, "hint": hint}

    def host_start(self, profile_id: str = "") -> dict[str, Any]:
        profile = self._profile(profile_id)
        if profile is None:
            return {"ok": False, "error": "找不到方案"}
        pad_port = self._pad_serial()
        ok = self.host.start(int(profile["species"]), str(profile.get("seed") or ""),
                             self.settings, pad_port=pad_port, pad_connected=self._pad_online())
        mode_txt = "本地局域网开房" if (self.settings.get("host") or {}).get("use_lan") else "板子开房"
        self.log("info" if ok else "error",
                 f"开房：{profile['name']} 编号 {profile['species']} 方式={mode_txt}"
                 + (f" 已启动（开房板 {self.host.radio_port(self.settings.get('host'))}）" if ok else " 失败"),
                 error=self.host.last_error)
        return {"ok": ok, **self.host.status(), "error": self.host.last_error}

    def _ensure_host(self) -> None:
        """确认开房进程属于当前趟；旧房间退出/残留后重新拉起（异步，不挡引擎）。

        必须区分“本趟刚开的房间”和“上一趟失败后还活着的旧进程”。上游开房脚本默认
        等控制台 300 秒后正常退出（返回码 0）；引擎的开房等待只有 180 秒。若引擎提前
        判失败、做恢复后直接复用旧进程，下一趟就会在等待连接中撞上旧进程退出，误报成
        开房板异常。这里由 _host_current_for_trip() 判断归属，旧进程先停，再开新房间。
        """
        try:
            profile = self.engine.profile or {}
            if not profile:
                return
            auto_start = bool((self.settings.get("host") or {}).get("auto_start", True))
            if self.host.running:
                cfg_lan = bool((self.settings.get("host") or {}).get("use_lan"))
                proc_lan = bool(getattr(self.host, "started_lan", cfg_lan))
                mode_changed = bool(proc_lan != cfg_lan)
                if not auto_start or self._host_current_for_trip():
                    return
                self.log("warn", ("开房方式已切换 → 先结束旧方式的房间，再按当前方式重新开房"
                                  if mode_changed else
                                  "上一趟的开房进程还在运行（旧房间）→ 先结束，再重新开房"))
            if not auto_start:
                return
            if not self.host.running:
                self.log("info", "开房程序没在跑 → 重新拉起（每趟都要一个新房间）")

            def run() -> None:
                with self._host_lock:
                    if self.host.running and (not auto_start or self._host_current_for_trip()):
                        return
                    # 上一趟的进程可能还没完全退出，串口（COM5）会被占着 → 先收尸再起
                    try:
                        self.host.stop()
                    except Exception:  # noqa: BLE001
                        pass
                    time.sleep(0.6)
                    r = self.host_start(str(profile.get("id") or ""))
                    if not r.get("ok"):
                        self.log("warn", f"开房第一次没起来（{r.get('error') or '未知'}），2 秒后重试")
                        time.sleep(2.0)
                        self.host_start(str(profile.get("id") or ""))

            threading.Thread(target=run, daemon=True, name="host-ensure").start()
        except Exception as exc:  # noqa: BLE001
            self.log("warn", f"重新开房失败：{exc}")

    def _host_current_for_trip(self) -> bool:
        """正在跑的开房进程是否属于当前这趟，而不是上一趟留下的旧房间。

        正常每趟都要一个新房间。唯一允许“进程早于本趟开始”的情况，是本次「开始」的
        第一趟复用 engine_start 刚预开的房间；从第二趟起，任何早于 trip_started 启动
        的进程都按旧房间处理。这样既不牺牲第一趟的预开房，也不会在失败恢复后误复用。
        """
        if not self.host.running:
            return False
        # 正在跑的房间是旧方式启动的，不算本趟的当前房间；尤其不能把切换方式前
        # 启动的板子房间当成刚切好的本地局域网房间直接复用。
        cfg_lan = bool((self.settings.get("host") or {}).get("use_lan"))
        proc_lan = bool(getattr(self.host, "started_lan", cfg_lan))
        if proc_lan != cfg_lan:
            return False
        started = float(getattr(self.host, "started_at", 0.0) or 0.0)
        if started <= 0:
            return True
        floor = float(getattr(self, "_host_run_floor", 0.0) or 0.0)
        if floor and started < floor:
            return False
        trip_no = int(getattr(self.engine, "session_trips", 0) or 0)
        trip_started = float(getattr(self.engine, "trip_started", 0.0) or 0.0)
        if trip_no > 0 and trip_started and started < trip_started:
            return False
        return True

    def _host_prestart(self, profile_id: str) -> None:
        """开跑时就开房，等游戏到匹配界面直接连。"""
        try:
            with self._host_lock:
                if self.host.running:
                    cfg_lan = bool((self.settings.get("host") or {}).get("use_lan"))
                    proc_lan = bool(getattr(self.host, "started_lan", cfg_lan))
                    if proc_lan != cfg_lan:
                        self.log("info", "开房方式已切换 → 先关闭旧方式的房间，按当前方式重新开房")
                        self.host.stop()
                        time.sleep(0.6)
                    else:
                        self.log("info", "开房进程已经在跑，复用")
                        return
                self.log("info", "提前开房：等游戏走到匹配界面就能直接连")
                r = self.host_start(profile_id)
            if not r.get("ok"):
                self.log("warn", f"提前开房没起来：{r.get('error') or '未知原因'}")
        except Exception as exc:  # noqa: BLE001
            self.log("error", f"提前开房失败：{exc}")

    def host_stop(self) -> dict[str, Any]:
        self.host.stop()
        return self.host.status()

    def host_logs(self, count: int = 80) -> list[str]:
        return self.host.logs(int(count))

    # ---------- 方案 ----------
    def _profile(self, profile_id: str) -> dict[str, Any] | None:
        for row in self.store.load():
            if row["id"] == profile_id:
                return row
        return None

    def profiles(self) -> dict[str, Any]:
        return {"profiles": self.store.load(), "species": species_table()}

    # ---------- 公开路线库（只读；上传由维护者手动提交） ----------
    ROUTES_BASE = "https://raw.githubusercontent.com/junlifun/max-lair-helper/main/routes"

    @staticmethod
    def _route_json(url: str, limit: int = 2 * 1024 * 1024) -> dict[str, Any]:
        import json as _json
        import urllib.request as _urllib
        req = _urllib.Request(url, headers={"User-Agent": "MaxLairHelper-RouteLib/1.0"})
        with _urllib.urlopen(req, timeout=12) as resp:
            if resp.status != 200:
                raise RuntimeError(f"HTTP {resp.status}")
            raw = resp.read(limit + 1)
        if len(raw) > limit:
            raise RuntimeError("路线文件过大")
        data = _json.loads(raw.decode("utf-8"))
        if not isinstance(data, dict):
            raise RuntimeError("路线文件格式不对")
        return data

    def routes_index(self) -> dict[str, Any]:
        """读取公开路线清单；只下载，不上传、不改用户配置。"""
        try:
            # raw.githubusercontent.com 会缓存约 5 分钟；加时间戳，推送后刷新就能看到新路线
            data = self._route_json(self.ROUTES_BASE + "/index.json?t=" + str(int(time.time())))
            rows = data.get("routes") if isinstance(data.get("routes"), list) else []
            out = []
            for row in rows:
                if not isinstance(row, dict):
                    continue
                fid = str(row.get("file") or "").strip()
                if not fid or not fid.endswith(".json") or ".." in fid.split("/"):
                    continue
                out.append({
                    "id": str(row.get("id") or fid),
                    "name": str(row.get("name") or "未命名路线"),
                    "species": int(row.get("species") or 0),
                    "boss": str(row.get("boss") or row.get("name") or ""),
                    "seed": str(row.get("seed") or ""),
                    "author": str(row.get("author") or ""),
                    "updated": str(row.get("updated") or ""),
                    "notes": str(row.get("notes") or ""),
                    "route_id": str(row.get("route_id") or row.get("id") or fid),
                    "file": fid,
                })
            return {"ok": True, "routes": out, "updated": str(data.get("updated") or "")}
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": f"读取路线库失败：{exc}", "routes": []}

    def routes_fetch(self, filename: str) -> dict[str, Any]:
        """读取单个路线文件；只允许 routes/ 下的 .json。"""
        name = str(filename or "").strip()
        parts = name.replace("\\", "/").split("/")
        if not name.endswith(".json") or ".." in parts or name.startswith("/"):
            return {"ok": False, "error": "路线文件名不合法"}
        try:
            # 路线文件名包含中文目录/名称，HTTP 路径必须做百分号编码（保留 /）。
            from urllib.parse import quote
            encoded = quote(name, safe="/")
            data = self._route_json(self.ROUTES_BASE + "/" + encoded + "?t=" + str(int(time.time())))
            return {"ok": True, "route": data, "file": name}
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": f"读取路线失败：{exc}"}

    def routes_download_all(self) -> dict[str, Any]:
        """一键下载清单里的全部路线，并作为预设导入。"""
        idx = self.routes_index()
        if not idx.get("ok"):
            return {"ok": False, "error": idx.get("error") or "读取路线库失败"}
        rows = [x for x in (idx.get("routes") or []) if isinstance(x, dict)]
        fetched: list[dict[str, Any]] = []
        errors: list[str] = []
        for row in rows:
            if row.get("active") is False:
                continue
            name = str(row.get("file") or "")
            got = self.routes_fetch(name)
            if not got.get("ok"):
                errors.append(f"{name}: {got.get('error') or '读取失败'}")
                continue
            route = got.get("route")
            if isinstance(route, dict):
                fetched.append(route)
        if not fetched:
            return {"ok": False, "error": "没有可下载的路线" + (("；" + errors[0]) if errors else "")}
        result = self.routes_import(fetched)
        result["downloaded"] = len(fetched)
        if errors:
            result["warnings"] = errors[:5]
        return result

    def routes_import(self, routes: list[dict[str, Any]]) -> dict[str, Any]:
        """把路线库里的路线作为新预设加入，不覆盖现有 profiles.json。"""
        import shutil
        import time as _time
        import uuid
        from core.profiles import normalize, species_table as _species_table

        if not isinstance(routes, list) or not routes:
            return {"ok": False, "error": "没有选择路线"}
        known = {int(s["id"]) for s in _species_table()}
        rows = self.store.load()
        existing = {str(r.get("id") or "") for r in rows}
        try:
            backup_dir = paths.data_dir() / "backups"
            backup_dir.mkdir(parents=True, exist_ok=True)
            if self.store.path.exists():
                shutil.copy2(self.store.path,
                             backup_dir / f"profiles-{_time.strftime('%Y%m%d-%H%M%S')}.json")
        except OSError:
            pass
        added = 0
        for raw in routes[:500]:
            if not isinstance(raw, dict):
                continue
            species = int(raw.get("species") or 0)
            if species not in known:
                continue
            item = normalize(raw)
            item["id"] = f"sp{species}-route-{uuid.uuid4().hex[:6]}"
            while item["id"] in existing:
                item["id"] = f"sp{species}-route-{uuid.uuid4().hex[:6]}"
            existing.add(item["id"])
            item["name"] = str(raw.get("name") or item["name"])
            item["enabled"] = False
            item["stats"] = {"runs": 0, "shinies": 0, "boss_shinies": 0, "first_run": ""}
            item["shiny_mark"] = ""
            item["route_id"] = str(raw.get("route_id") or raw.get("id") or "").strip()[:80]
            notes = str(raw.get("notes") or "").strip()
            if not notes:
                notes = "路线库" + (f" · {raw.get('author')}" if raw.get("author") else "")
            item["notes"] = notes
            item["updated"] = _time.strftime("%Y-%m-%d %H:%M:%S")
            rows.append(item)
            added += 1
        if added:
            self.store.save_all(rows)
        return {"ok": True, "added": added, "profiles": rows}

    def export_preset(self, profile: dict[str, Any]) -> dict[str, Any]:
        """用 pywebview 的原生保存对话框导出；不用 tkinter（打包运行时缺 Tcl 数据）。"""
        import json as _json
        import re as _re
        if not isinstance(profile, dict) or not profile:
            return {"ok": False, "error": "没有可导出的预设"}
        # 前端页面可能还是运行前加载的旧快照；导出时补上磁盘里最新的时间轴。
        pid0 = str(profile.get("id") or "")
        if pid0:
            saved = self._profile(pid0)
            if saved and saved.get("timings"):
                profile = dict(profile)
                profile["timings"] = saved.get("timings") or []
        name = str(profile.get("name") or "宝可梦")
        name = _re.sub(r'[\\/:*?"<>|]+', "_", name).strip() or "宝可梦"
        pid = str(profile.get("id") or "preset")
        filename = f"{name}-{pid}.json"
        initial = Path.home() / "Downloads"
        if not initial.is_dir():
            initial = Path.home()
        try:
            import webview
            wins = getattr(webview, "windows", None) or []
            win = wins[0] if wins else globals().get("_APP_WINDOW")
            if win is None:
                return {"ok": False, "error": "窗口还没准备好，稍后再试"}
            result = win.create_file_dialog(
                webview.SAVE_DIALOG, directory=str(initial),
                save_filename=filename,
                file_types=("JSON 文件 (*.json)", "所有文件 (*.*)"),
            )
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": f"打开保存对话框失败：{exc}"}
        if not result:
            return {"ok": False, "cancelled": True}
        path = result[0] if isinstance(result, (list, tuple)) else str(result)
        if not path:
            return {"ok": False, "cancelled": True}
        try:
            Path(path).write_text(_json.dumps(profile, ensure_ascii=False, indent=2),
                                  encoding="utf-8")
        except OSError as exc:
            return {"ok": False, "error": f"写入失败：{exc}"}
        return {"ok": True, "path": str(path)}

    def profile_save(self, profile: dict[str, Any]) -> dict[str, Any]:
        rows = self.store.upsert(profile)
        self.log("info", f"方案已保存：{profile.get('name', '')}")
        return {"profiles": rows}

    def profile_delete(self, profile_id: str) -> dict[str, Any]:
        return {"profiles": self.store.delete(profile_id)}

    def profile_copy(self, profile_id: str) -> dict[str, Any]:
        src = self._profile(profile_id)
        if src is None:
            return {"ok": False, "error": "找不到方案"}
        import copy
        import uuid

        item = copy.deepcopy(src)
        item["id"] = f"{src['id'].split('-')[0]}-{uuid.uuid4().hex[:6]}"
        item["name"] = src["name"] + "·副本"
        item["enabled"] = False
        item.pop("timings", None)
        return {"profiles": self.store.upsert(item), "id": item["id"]}

    def profile_new(self, profile_id: str) -> dict[str, Any]:
        """新建一套空白预设，只继承当前宝可梦，不复制任何配置。"""
        src = self._profile(profile_id)
        if src is None:
            return {"ok": False, "error": "找不到方案"}
        item = new_profile({
            "id": src["species"],
            "zh": src.get("name", ""),
            "en": src.get("en", ""),
        })
        item["enabled"] = False
        return {"profiles": self.store.upsert(item), "id": item["id"]}

    def profile_paste(self, source: dict[str, Any], target_id: str,
                      source_name: str = "") -> dict[str, Any]:
        return self.store.paste(source or {}, str(target_id or ""), str(source_name or ""))

    def profile_mark(self, profile_id: str, mark: str = "") -> dict[str, Any]:
        row = self.store.set_mark(str(profile_id or ""), str(mark or ""))
        if row is None:
            return {"ok": False, "error": "找不到方案"}
        return {"ok": True, "profile": row, "profiles": self.store.load()}

    def profile_rename(self, profile_id: str, preset_name: str = "") -> dict[str, Any]:
        r = self.store.rename(str(profile_id or ""), str(preset_name or ""))
        if r is None:
            return {"ok": False, "error": "找不到方案"}
        return {"ok": True, **r}

    # ---------- 识别 ----------
    def labels(self) -> dict[str, Any]:
        frame = self.capture.frame()
        rows = []
        for key in self.templates.names():
            tpl = self.templates.get(key)
            rows.append({"key": key, "name": tpl.name if tpl else key,
                         "threshold": tpl.threshold if tpl else 94.0,
                         "size": tpl.size if tpl else (0, 0)})
        return {"labels": rows, "groups": {k: list(v) for k, v in GROUPS.items()},
                "has_frame": frame is not None}

    def labels_reload(self) -> dict[str, Any]:
        names = self.templates.reload()
        self.log("info", f"标签已重载：{len(names)} 个")
        return {"labels": names}

    def probe(self, group: str = "") -> dict[str, Any]:
        frame = self.capture.frame()
        if frame is None:
            return {"scores": {}, "jpeg": ""}
        keys = self.templates.group_names(group) if group in ALL_GROUPS else self.templates.names()
        results = self.templates.match_many(frame, keys)
        scores = {k: {"score": r.score, "threshold": r.threshold, "rect": r.rect}
                  for k, r in sorted(results.items(), key=lambda kv: kv[1].score, reverse=True)}
        return {"scores": scores, "jpeg": self.capture.jpeg(width=1280)}

    def label_sample(self, name: str, x: int, y: int, w: int, h: int,
                     threshold: float = 94) -> dict[str, Any]:
        frame = self.capture.frame()
        if frame is None:
            return {"ok": False, "error": "没有画面，无法采样"}
        name = str(name).strip()
        if not name:
            return {"ok": False, "error": "标签名不能为空"}
        try:
            path = self.templates.add_from_frame(name, frame, (x, y, w, h), float(threshold))
        except (ValueError, OSError) as exc:
            return {"ok": False, "error": str(exc)}
        self.log("info", f"已采样标签：{name}", path=str(path))
        return {"ok": True, "path": str(path), "labels": self.templates.names()}

    # ---------- 状态机 ----------
    def engine_start(self, profile_id: str, dry_run: bool = True, single_step: bool = False,
                     resume: str = "") -> dict[str, Any]:
        if (getattr(self, "_debug_lan_running", False)
                or getattr(self, "_debug_recovering", False)):
            return {"ok": False, "error": "调试流程正在执行；请先停止调试，再开始刷"}
        profile = self._profile(profile_id)
        if profile is None:
            return {"ok": False, "error": "找不到方案"}
        if not self.capture.has_signal():
            self.log("warn", "采集卡没有画面信号，先确认 NS 已输出")
        self._load_stat(profile)
        self._error_last_text = ""
        # 开房要提前跑：等游戏走到匹配界面时房间已经建好，到了直接连
        host_cfg = self.settings.get("host") or {}
        want_species = int(profile.get("species") or 0)
        want_seed = str(profile.get("seed") or "").strip()
        if not self.engine.running:
            # 新开始会开新房间；这个时间点之后的预开进程才属于本次运行。重复点击开始
            # （引擎仍在跑）不能改它，否则会把当前正在用的合法房间误判为旧进程。
            self._host_run_floor = time.time()
        # 「继续刷」是接中途的房间：绝不能在这里重开/关掉开房进程，否则会打断已有房间
        if not str(resume or "").strip():
            if self.host.running:
                same = (int(self.host.species or 0) == want_species
                        and str(self.host.seed or "") == want_seed)
                if same:
                    if self.engine.running:
                        self.log("info", "任务已经在运行，保持当前房间不动")
                    elif host_cfg.get("auto_start", True) and not dry_run:
                        self.log("info", "发现上一次残留的开房进程；首趟开始前会结束它并重新开房")
                    else:
                        self.log("info", f"同一个房间已经在开（编号 {want_species} / seed {want_seed or '随机'}），直接复用")
                else:
                    self.log("warn", f"已有一个房间在开（编号 {self.host.species} / seed "
                                     f"{self.host.seed or '随机'}），和当前方案不一致 → 关掉重开")
                    self.host.stop()
                    time.sleep(0.5)
            if host_cfg.get("auto_start", True) and not self.host.running and not dry_run:
                threading.Thread(target=self._host_prestart, args=(profile_id,),
                                 daemon=True, name="host-prestart").start()
        ok = self.engine.start(profile, dry_run=bool(dry_run), single_step=bool(single_step),
                               resume=str(resume or ""))
        self.log("info" if ok else "warn",
                 f"状态机{'启动' if ok else '已在运行'}：{profile['name']}"
                 f"（{'演练' if dry_run else '实跑'}{'·逐步调试' if single_step else ''}）")
        return {"ok": ok, **self.engine.status()}

    def engine_stop(self) -> dict[str, Any]:
        self.engine.stop()
        self.log("info", "状态机已停止")
        return self.engine.status()

    def engine_finish(self) -> dict[str, Any]:
        """结束停止：等当前这一趟结算并回到洞口后再停，不开始下一趟。"""
        if not self.engine.request_finish():
            return {"ok": False, "error": "当前没有正在运行的任务"}
        return self.engine.status()

    def engine_pause(self) -> dict[str, Any]:
        self.engine.pause()
        return self.engine.status()

    def engine_resume(self) -> dict[str, Any]:
        self.engine.resume()
        return self.engine.status()

    def engine_ack_error(self, expected: str = "") -> dict[str, Any]:
        """用户点了「我知道了」：清掉停止后的错误提示，不再把旧错误当当前状态。"""
        if self.engine.running:
            return {"ok": False, "error": "自动化仍在运行，稍后再确认错误提示"}
        current = str(getattr(self.engine, "last_error", "") or "").strip()
        wanted = str(expected or "").strip()
        if wanted and current and wanted != current:
            return {"ok": False, "error": "错误内容已经更新，请查看新的提示"}
        self.engine.last_error = ""
        self._error_last_text = ""
        self.log("info", "用户已确认运行错误提示")
        return {"ok": True, "engine": self.engine.status()}

    def engine_step(self) -> dict[str, Any]:
        self.engine.step()
        return self.engine.status()

    # ---------- 设置 ----------
    def dialog_capture(self, screenshot: bool = True, log: bool | None = None) -> dict[str, Any]:
        """分别开关对话截图 / dialog.jsonl。旧调用只传一个参数时两个一起开/关。"""
        if log is None:
            log = screenshot
        shot = bool(screenshot)
        log_on = bool(log)
        try:
            self.settings = settings_mod.save({
                "dialog": {
                    "enabled": bool(shot or log_on),
                    "screenshot": shot,
                    "log": log_on,
                },
            })
        except OSError as exc:
            return {"ok": False, "error": f"保存设置失败：{exc}"}
        try:
            self.engine.set_dialog_capture(shot, log_on)
        except Exception:  # noqa: BLE001
            pass
        self.log(
            "info",
            f"对话采集：截图{'已开启' if shot else '已关闭'}，"
            f"日志{'已开启' if log_on else '已关闭'}"
            + ("（两项都关：不再 OCR、不写文件）" if not (shot or log_on) else ""),
        )
        return {
            "ok": True, "enabled": bool(shot or log_on),
            "screenshot": shot, "log": log_on,
        }

    def get_settings(self) -> dict[str, Any]:
        return self.settings

    def save_settings(self, patch: dict[str, Any]) -> dict[str, Any]:
        self.settings = settings_mod.save(patch or {})
        try:
            flow = (patch or {}).get("flow") or {}
            if "auto_recover" in flow:
                self.engine.set_auto_recover(bool(flow.get("auto_recover")))
            if "boss_shiny_exit" in flow:
                self.engine.set_boss_exit(bool(flow.get("boss_shiny_exit")))
            debug = (patch or {}).get("debug") or {}
            if "boss_judge_shot" in debug:
                self.engine.set_boss_judge_shot(bool(debug.get("boss_judge_shot")))
        except Exception:  # noqa: BLE001
            pass
        # 手柄服务地址可能被改了：不重建客户端的话，保存后还是连旧端口
        pad_cfg = self.settings.get("pad") or {}
        if (pad_cfg.get("host"), pad_cfg.get("port")) != (self.pad.host, self.pad.port):
            self.pad.close()
            self.pad = PadClient(str(pad_cfg.get("host") or "127.0.0.1"), int(pad_cfg.get("port") or 47800))
            self.engine.pad = self.pad
        self.log("info", "设置已保存")
        # 刚打开「开机自动启动」：立刻拉起来，不用等下次重启
        pad_cfg = self.settings.get("pad") or {}
        if pad_cfg.get("autostart") and not self.pad_service.running and not self.pad_service.port_open():
            threading.Thread(target=self._pad_boot, daemon=True, name="pad-boot-now").start()
        return self.settings

    def dialog_peek(self) -> dict[str, Any]:
        """立刻识别一次底部对话框：返回文字 + 黑白样式（用于校准 ROI / 看识别效果）。"""
        try:
            import numpy as np
            from core.ocr import ROI
            frame = self.capture.fresh_frame(max_age=2.0)
            if frame is None:
                return {"ok": False, "error": "没有画面"}
            fh, fw = frame.shape[:2]
            kx, ky = fw / 1920.0, fh / 1080.0
            x, y, w, h = ROI["dialog_band"]
            band = frame[int(y * ky):int((y + h) * ky), int(x * kx):int((x + w) * kx)]
            if band.size == 0:
                return {"ok": False, "error": "对话带区域为空"}
            from core.engine import dialog_frame, _dlg_norm
            kind, box = dialog_frame(band)
            if not kind:
                return {"ok": True, "style": "", "text": "", "kind": "none"}
            bx, by, bw, bh = box
            hh = bh // 2
            rx0, ry0 = ROI["dialog_band"][0], ROI["dialog_band"][1]
            parts = []
            for (ry, rh) in ((by + 10, max(24, hh - 12)), (by + hh, max(24, bh - hh - 8))):
                rect = (rx0 + (bx + 16) / kx, ry0 + ry / ky,
                        max(40, bw - 32) / kx, rh / ky)
                info = self.engine.ocr.probe(frame, rect, (), invert=False)
                txt = str(info.get("raw") or "").strip()
                if len(txt) < 2:
                    alt = self.engine.ocr.probe(frame, rect, (), invert=True)
                    alt_txt = str(alt.get("raw") or "").strip()
                    if len(alt_txt) > len(txt):
                        txt = alt_txt
                if txt:
                    parts.append(txt)
            return {"ok": True, "style": kind, "text": "\n".join(parts), "kind": "dialog"}
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": str(exc)}

    def target_peek(self) -> dict[str, Any]:
        """识别一次战斗目标页：顶部神兽名字 / 中间已选目标名字 / 是否一致。"""
        try:
            from core.ocr import ROI
            from core.engine import _dlg_norm
            frame = self.capture.fresh_frame(max_age=2.0)
            if frame is None:
                return {"ok": False, "error": "没有画面"}
            out = {}
            for key in ("battle_top_name", "battle_target_name"):
                info = self.engine.ocr.probe(frame, ROI[key], ())
                out[key] = _dlg_norm(str(info.get("raw") or ""))
            top, tgt = out["battle_top_name"], out["battle_target_name"]
            state = "none"
            if len(top) >= 2 and len(tgt) >= 2:
                state = "match" if (top == tgt or top in tgt or tgt in top) else "mismatch"
            return {"ok": True, "top": top, "target": tgt, "state": state}
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": str(exc)}

    def shiny_peek(self) -> dict[str, Any]:
        """只读：看当前画面是不是闪光详情页，以及有没有红四角星（不发按键）。"""
        try:
            from core.ocr import ROI
            frame = self.capture.fresh_frame(max_age=2.0)
            if frame is None:
                return {"ok": False, "error": "没有画面"}
            score = 0.0
            try:
                res = self.templates.match_many(frame, ("闪光",))
                got = res.get("闪光")
                score = float(getattr(got, "score", 0.0) or 0.0) if got else 0.0
            except Exception:  # noqa: BLE001
                score = 0.0
            detail = ""
            try:
                info = self.engine.ocr.probe(frame, ROI["summary_panel"],
                                             ("名字", "初训家", "ID", "属性"))
                detail = str(info.get("hit") or "")
            except Exception:  # noqa: BLE001
                detail = ""
            return {"ok": True, "score": round(score, 1), "shiny": score >= 85.0,
                    "detail_page": bool(detail), "detail_hit": detail}
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": str(exc)}

    def captures(self, profile_id: str = "") -> dict[str, Any]:
        """打开截图文件夹；带 profile_id 时打开这只神兽自己的子文件夹。"""
        import re as _re
        base = paths.captures_dir()
        sub = ""
        pid = str(profile_id or "").strip()
        if pid:
            try:
                prof = next((x for x in self.store.load() if str(x.get("id")) == pid), None)
                if prof:
                    sub = str(prof.get("name") or "")
            except Exception:  # noqa: BLE001
                sub = ""
        if sub:
            sub = _re.sub(r'[\\/:*?"<>|]', "_", sub)[:40]
            base = base / sub
        base.mkdir(parents=True, exist_ok=True)
        subprocess.Popen(["explorer", str(base)])
        return {"ok": True, "path": str(base)}

    def _backfill_shiny_records(self) -> None:
        """把旧版已有的闪光截图补成名字/日期记录，图片以后丢了也还能看到记录。"""
        try:
            base = paths.captures_dir()
            if not base.is_dir():
                return
            target = paths.data_dir() / "shiny_records.json"
            rows: list[dict[str, Any]] = []
            known: set[str] = set()
            if target.is_file():
                try:
                    data = json.loads(target.read_text(encoding="utf-8"))
                    raw = data.get("items") if isinstance(data, dict) else data
                    if isinstance(raw, list):
                        rows = [x for x in raw if isinstance(x, dict)]
                        known = {str(x.get("image") or "") for x in rows if x.get("image")}
                except (OSError, ValueError):
                    rows, known = [], set()
            added = False
            for folder in [base] + [p for p in base.iterdir() if p.is_dir()]:
                for f in list(folder.glob("shiny_*.jpg")) + list(folder.glob("shiny_*.png")):
                    try:
                        rel = f.relative_to(base).as_posix()
                        if rel in known:
                            continue
                        stem = f.stem
                        m = re.match(r"shiny_\d{8}_\d{6}_(.+?)_i\d+$", stem)
                        name = (m.group(1).replace("_", " ") if m else stem)
                        rows.append({
                            "name": name,
                            "mon": "" if folder == base else folder.name,
                            "boss": False,
                            "time": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(f.stat().st_mtime)),
                            "mtime": int(f.stat().st_mtime),
                            "image": rel,
                            "index": 0,
                        })
                        known.add(rel)
                        added = True
                    except OSError:
                        continue
            if added:
                rows = rows[-5000:]
                tmp = target.with_suffix(".json.tmp")
                tmp.write_text(json.dumps({"version": 1, "items": rows},
                                          ensure_ascii=False, indent=2), encoding="utf-8")
                os.replace(tmp, target)
        except Exception:
            pass

    def shots(self) -> dict[str, Any]:
        """只读：合并截图文件和 shiny_records.json 记录。

        图片存在优先展示图片；图片被删/丢失时，仍按记录展示名字和日期。
        不移动/删除任何文件。
        """
        base = paths.captures_dir()
        items: list[dict[str, Any]] = []
        by_rel: dict[str, dict[str, Any]] = {}
        if base.is_dir():
            dirs = [base] + sorted([p for p in base.iterdir() if p.is_dir()],
                                   key=lambda p: p.name)
            for folder in dirs:
                try:
                    files = list(folder.glob("*.png")) + list(folder.glob("*.jpg")) \
                        + list(folder.glob("*.jpeg"))
                except OSError:
                    continue
                for f in files:
                    try:
                        st = f.stat()
                    except OSError:
                        continue
                    rel = f.relative_to(base).as_posix()
                    item = {
                        "url": "/captures/" + rel,
                        "name": f.stem,
                        "mon": "" if folder == base else folder.name,
                        "size": int(st.st_size),
                        "mtime": int(st.st_mtime),
                        "time": time.strftime("%m-%d %H:%M", time.localtime(st.st_mtime)),
                        "image": rel,
                        "missing": False,
                    }
                    items.append(item)
                    by_rel[rel] = item
        # 补上“图片已经不在，但名字/日期仍然保留”的记录
        records_file = paths.data_dir() / "shiny_records.json"
        if records_file.is_file():
            try:
                data = json.loads(records_file.read_text(encoding="utf-8"))
                rows = data.get("items") if isinstance(data, dict) else data
                if not isinstance(rows, list):
                    rows = []
            except (OSError, ValueError):
                rows = []
            for row in rows:
                if not isinstance(row, dict):
                    continue
                rel = str(row.get("image") or "").strip()
                name = str(row.get("name") or "").strip() or "未识别"
                mon = str(row.get("mon") or "").strip()
                ts = int(row.get("mtime") or 0)
                stamp = str(row.get("time") or "")
                if rel and rel in by_rel:
                    # 图片存在：用真实文件信息，补上记录里的名字
                    item = by_rel[rel]
                    item["name"] = name or item.get("name") or ""
                    item["mon"] = mon or item.get("mon") or ""
                    item["boss"] = bool(row.get("boss"))
                    item["recorded"] = True
                    if stamp:
                        item["time"] = stamp
                    if ts:
                        item["mtime"] = ts
                    continue
                items.append({
                    "url": "",
                    "name": name,
                    "mon": mon,
                    "size": 0,
                    "mtime": ts or int(time.time()),
                    "time": stamp or time.strftime("%m-%d %H:%M", time.localtime(ts or time.time())),
                    "image": rel,
                    "missing": True,
                    "boss": bool(row.get("boss")),
                    "recorded": True,
                })
        items.sort(key=lambda x: x["mtime"], reverse=True)
        return {"items": items, "count": len(items)}

    def folder(self, which: str = "labels") -> dict[str, Any]:
        targets = {"app": paths.app_dir(), "data": paths.data_dir(),
                   "labels": paths.labels_dir(), "captures": paths.captures_dir(),
                   "logs": paths.logs_dir(), "keys": paths.keys_dir(),
                   "dialog": paths.dialog_dir(), "cache": paths.cache_dir(),
                   "boss_judge": paths.boss_judge_dir()}
        path = targets.get(str(which))
        if path is None:
            return {"ok": False}
        path.mkdir(parents=True, exist_ok=True)
        subprocess.Popen(["explorer", str(path)])
        return {"ok": True, "path": str(path)}


def _place_window_center(window, cx: int, cy: int) -> None:
    """窗口缩放后围绕原中心放置，避免 pywebview 固定 WEST 把窗口推到左边/屏外。"""
    try:
        import ctypes
        from ctypes import wintypes
        native = getattr(window, "native", None)
        if native is None:
            return
        h = native.Handle
        hwnd = int(h.ToInt64()) if hasattr(h, "ToInt64") else int(h)
        if not hwnd:
            return
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        if user32.IsZoomed(hwnd) or user32.IsIconic(hwnd):
            return

        class POINT(ctypes.Structure):
            _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]

        class RECT(ctypes.Structure):
            _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                        ("right", ctypes.c_long), ("bottom", ctypes.c_long)]

        class MONITORINFO(ctypes.Structure):
            _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", RECT),
                        ("rcWork", RECT), ("dwFlags", wintypes.DWORD)]

        rect = RECT()
        if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
            return
        w, ht = rect.right - rect.left, rect.bottom - rect.top
        mon = user32.MonitorFromPoint(POINT(int(cx), int(cy)), 2)
        info = MONITORINFO()
        info.cbSize = ctypes.sizeof(MONITORINFO)
        if not mon or not user32.GetMonitorInfoW(mon, ctypes.byref(info)):
            return
        work = info.rcWork
        x = int(cx) - w // 2
        y = int(cy) - ht // 2
        x = max(work.left, min(x, max(work.left, work.right - w)))
        y = max(work.top, min(y, max(work.top, work.bottom - ht)))
        user32.SetWindowPos(hwnd, 0, x, y, 0, 0,
                            0x0001 | 0x0004 | 0x0010)  # NOSIZE|NOZORDER|NOACTIVATE
    except Exception:
        pass


def _clamp_window(window) -> None:
    """把窗口限制在当前显示器的工作区内，避免缩小时跑到屏幕外。"""
    try:
        import ctypes
        from ctypes import wintypes
        native = getattr(window, "native", None)
        if native is None:
            return
        h = native.Handle
        hwnd = int(h.ToInt64()) if hasattr(h, "ToInt64") else int(h)
        if not hwnd:
            return
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        if user32.IsZoomed(hwnd) or user32.IsIconic(hwnd):
            return

        class RECT(ctypes.Structure):
            _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                        ("right", ctypes.c_long), ("bottom", ctypes.c_long)]

        class MONITORINFO(ctypes.Structure):
            _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", RECT),
                        ("rcWork", RECT), ("dwFlags", wintypes.DWORD)]

        rect = RECT()
        if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
            return
        mon = user32.MonitorFromWindow(hwnd, 2)  # nearest
        info = MONITORINFO()
        info.cbSize = ctypes.sizeof(MONITORINFO)
        if not mon or not user32.GetMonitorInfoW(mon, ctypes.byref(info)):
            return
        work = info.rcWork
        w, hgt = rect.right - rect.left, rect.bottom - rect.top
        x = max(work.left, min(rect.left, max(work.left, work.right - w)))
        y = max(work.top, min(rect.top, max(work.top, work.bottom - hgt)))
        if x != rect.left or y != rect.top:
            user32.SetWindowPos(hwnd, 0, x, y, 0, 0,
                                0x0001 | 0x0004 | 0x0010)  # NOSIZE|NOZORDER|NOACTIVATE
    except Exception:
        pass


def _apply_window_icon(window) -> None:
    """让标题栏/任务栏使用项目图标，而不是随包 pythonw 的 Python 图标。

    注意：pywebview 的 func 线程在窗口创建前就启动，而 WinForms 会在
    初始化末尾再设置一次 Python 图标。这里必须等窗口 shown 后再设置，
    并重复一次，避免被覆盖。
    """
    import ctypes
    import ctypes.wintypes as wintypes
    import time as _time

    ico = paths.resources_dir() / "app.ico"
    if not ico.is_file():
        return
    try:
        ev = getattr(getattr(window, "events", None), "shown", None)
        if ev is not None:
            ev.wait(10)
    except Exception:
        pass

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    WM_SETICON = 0x0080
    IMAGE_ICON = 1
    LR_LOADFROMFILE = 0x0010
    GCLP_HICON = -14
    GCLP_HICONSM = -34
    user32.LoadImageW.argtypes = [wintypes.HINSTANCE, wintypes.LPCWSTR, wintypes.UINT,
                                  ctypes.c_int, ctypes.c_int, wintypes.UINT]
    user32.LoadImageW.restype = wintypes.HANDLE
    user32.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT,
                                    wintypes.WPARAM, wintypes.LPARAM]
    user32.SendMessageW.restype = wintypes.LPARAM
    try:
        user32.SetClassLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_void_p]
        user32.SetClassLongPtrW.restype = ctypes.c_void_p
    except Exception:
        pass

    handles = []
    try:
        small = user32.LoadImageW(None, str(ico), IMAGE_ICON, 16, 16, LR_LOADFROMFILE)
        big = user32.LoadImageW(None, str(ico), IMAGE_ICON, 32, 32, LR_LOADFROMFILE)
        if small:
            handles.append(small)
        if big:
            handles.append(big)
        for _ in range(8):
            native = getattr(window, "native", None)
            hwnd = 0
            if native is not None:
                try:
                    # pythonnet 的 Handle 是 System.IntPtr，不能直接 int()；
                    # 之前这里抛异常被吞掉，导致图标一直没设置。
                    h = native.Handle
                    hwnd = int(h.ToInt64()) if hasattr(h, "ToInt64") else int(h)
                except Exception:
                    hwnd = 0
            if hwnd:
                if small:
                    user32.SendMessageW(hwnd, WM_SETICON, 0, small)
                if big:
                    user32.SendMessageW(hwnd, WM_SETICON, 1, big)
                try:
                    if small:
                        user32.SetClassLongPtrW(hwnd, GCLP_HICONSM, small)
                    if big:
                        user32.SetClassLongPtrW(hwnd, GCLP_HICON, big)
                except Exception:
                    pass
                _time.sleep(0.45)
            else:
                _time.sleep(0.25)
        window._dsh_icon_handles = handles
        _clamp_window(window)
    except Exception:
        pass



def create_app(api: Api) -> Flask:
    app = Flask(__name__, static_folder=None)
    app.config["MAX_CONTENT_LENGTH"] = 450 * 1024 * 1024

    @app.after_request
    def _no_cache(resp):
        # 页面和静态资源一律不缓存：改了前端之后，窗口里刷新就能看到，不用清缓存
        if not request.path.startswith("/api/"):
            resp.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
            resp.headers["Pragma"] = "no-cache"
            resp.headers["Expires"] = "0"
        return resp

    @app.route("/")
    def index():
        return send_from_directory(str(UI_DIR), "index.html")

    @app.route("/favicon.ico")
    def favicon():
        # 浏览器默认会要这个小图标，给空的就少一条 404 噪声
        return ("", 204)

    # 只读：让界面内直接显示 运行/captures 里的闪光截图（不打开资源管理器）。
    # 必须注册在 /<path:filename> 之前，否则会被通用静态路由抢走。
    @app.route("/captures/<path:filename>")
    def capture_file(filename: str):
        return send_from_directory(str(paths.captures_dir()), filename, max_age=0)

    @app.route("/<path:filename>")
    def static_files(filename: str):
        return send_from_directory(str(UI_DIR), filename)

    @app.route("/api/update_manual", methods=["POST"])
    def update_manual():
        storage = request.files.get("file")
        if storage is None or not storage.filename:
            return jsonify({"ok": False, "error": "请选择一个 .zip 或 .exe 更新包"}), 400
        return jsonify(api.local_update.stage(storage))

    @app.route("/api/update_manual_install", methods=["POST"])
    def update_manual_install():
        return jsonify(api.local_update.install())

    @app.route("/api/sprite/<int:idx>.png")
    def sprite_png(idx: int):
        path = api.sprites.display_path(idx)
        try:
            if path.is_file():
                return send_file(path, mimetype="image/png", max_age=3600)
        except OSError:
            pass
        return ("", 404)

    @app.route("/api/<name>", methods=["POST", "GET"])
    def api_call(name: str):
        method = getattr(api, name, None)
        if not callable(method) or name.startswith("_"):
            return jsonify({"ok": False, "error": f"未知接口 {name}"}), 404
        body = request.get_json(silent=True)
        args = body if isinstance(body, list) else ([body] if isinstance(body, dict) else [])
        try:
            result = method(*args)
            return jsonify({"ok": True, "result": result})
        except TypeError as exc:
            api.log("error", f"接口 {name} 参数错误：{exc}")
            return jsonify({"ok": False, "error": f"参数错误：{exc}"}), 400
        except Exception as exc:  # noqa: BLE001 - 统一回传
            api.log("error", f"接口 {name} 异常：{exc}")
            # 界面上只留一句，完整堆栈写进 logs/app.log，方便定位
            try:
                import traceback
                print(f"[api-error] {name}: {exc}", flush=True)
                print(traceback.format_exc(), flush=True)
            except Exception:  # noqa: BLE001
                pass
            return jsonify({"ok": False, "error": str(exc)}), 500

    return app


def _open_window(url: str) -> None:
    candidates = [
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    ]
    exe = next((p for p in candidates if Path(p).is_file()), "")
    if not exe:
        webbrowser.open(url)
        return
    subprocess.Popen(
        [exe, f"--app={url}", "--window-size=1680,1020", "--window-position=40,20",
         "--force-device-scale-factor=1", "--no-first-run", "--disable-features=Translate",
         "--disable-background-timer-throttling", "--disable-backgrounding-occluded-windows",
         "--disable-renderer-backgrounding",
         "--user-data-dir=" + str(paths.edge_profile_dir())],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )


def _cleanup_owned_children(include_owner: bool = False) -> None:
    """只清理归属明确的自家子进程；启动默认只清旧实例遗留，退出时可清自家残留。"""
    if _TEST_UI or _mock_hardware_mode():
        return
    try:
        from core.proc import cleanup_stale_children
        cleanup_stale_children(include_owner=include_owner)
    except Exception:  # noqa: BLE001
        pass


def _server_alive(port: int) -> bool:
    """接口能应答才算"真的有实例在跑"；只有端口在 listen 可能是刚退出/TIME_WAIT。"""
    try:
        import urllib.request
        req = urllib.request.Request(f"http://127.0.0.1:{port}/api/ping", data=b"[]",
                                     headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(req, timeout=1.0) as resp:
            return resp.status == 200
    except Exception:  # noqa: BLE001
        return False


def _port_open(port: int) -> bool:
    """18766 上有没有人在听：有就说明已经开了一个实例。"""
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.5):
            return True
    except OSError:
        return False


def _set_console_title(title: str) -> None:
    """给 CMD 窗口起个名字，任务栏里能一眼认出来；没有控制台时静默跳过。"""
    try:
        import ctypes

        ctypes.windll.kernel32.SetConsoleTitleW(title)
    except Exception:  # noqa: BLE001 - 非 Windows / 无控制台就算了
        pass


def _ensure_stdout() -> None:
    """pythonw 启动时没有控制台，print 会报错——把输出重定向到日志文件。"""
    if sys.stdout is not None and sys.stderr is not None:
        return
    try:
        paths.logs_dir().mkdir(parents=True, exist_ok=True)
        stream = open(paths.logs_dir() / "app.log", "a", encoding="utf-8", buffering=1)
        if sys.stdout is None:
            sys.stdout = stream
        if sys.stderr is None:
            sys.stderr = stream
    except Exception:  # noqa: BLE001
        pass


def _kill_other_instances() -> None:
    """关掉其它正在跑的本程序实例（不含自己）。"""
    import os
    import subprocess
    me = os.getpid()
    try:
        out = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             "Get-CimInstance Win32_Process | Where-Object { $_.Name -in @('python.exe','pythonw.exe') -and "
             "$_.CommandLine -like '*app.py*' } | Select-Object ProcessId | ConvertTo-Json -Compress"],
            capture_output=True, text=True, timeout=15, encoding="utf-8", errors="replace",
        ).stdout.strip()
        data = json.loads(out) if out else []
        if isinstance(data, dict):
            data = [data]
        for row in data:
            pid = int(row.get("ProcessId") or 0)
            if pid and pid != me:
                subprocess.run(["taskkill", "/PID", str(pid), "/F"], capture_output=True)
    except Exception:  # noqa: BLE001
        pass


_HW_LOCK_HANDLE = None


def _acquire_hardware_lock() -> bool:
    """保证同一时间只有一个实例能使用手柄/开房硬件。

    源码测试模式（无硬件）不加锁，可以和正式版同时打开；
    源码正常模式、安装版会竞争这个全局互斥体，后来者直接退出，
    不会被“关闭已有实例”逻辑误杀。
    """
    global _HW_LOCK_HANDLE
    if _TEST_UI and _mock_hardware_mode():
        return True
    try:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateMutexW.restype = ctypes.c_void_p
        handle = kernel32.CreateMutexW(None, False, "Global\\MaxLairHelper-Hardware")
        if not handle:
            return True
        if ctypes.get_last_error() == 183:  # ERROR_ALREADY_EXISTS
            ctypes.windll.user32.MessageBoxW(
                None,
                "已经有一个极巨大冒险助手正在使用手柄和开房服务。\n\n"
                "请不要重复打开正式版/源码正常模式。\n"
                "如果只想看 UI，请双击「启动-源码测试.bat」，它不会占用硬件。",
                WINDOW_TITLE, 0x40)
            return False
        _HW_LOCK_HANDLE = handle
        return True
    except Exception:
        return True


def main() -> None:
    _ensure_stdout()
    if not _acquire_hardware_lock():
        return
    # 前端每秒轮询 6~8 次（预览/状态/日志），werkzeug 默认每个请求打一行，
    # 控制台会被刷屏、真出错反而看不见。这里只关访问日志，异常仍按 ERROR 打印。
    logging.getLogger("werkzeug").setLevel(logging.WARNING)
    _set_console_title(WINDOW_TITLE)
    url = f"http://127.0.0.1:{PORT}/"
    if _port_open(PORT):
        # 单实例判断：不能只看端口——上一个实例刚退出时端口还在 TIME_WAIT，
        # 直接"打开窗口"会留下一个连不上的 Edge 窗口。
        # 这里连续 4 次（约 2 秒）接口都能应答，才算真的有实例。
        alive = 0
        for _ in range(6):
            alive = alive + 1 if _server_alive(PORT) else 0
            if alive >= 4:
                break
            time.sleep(0.5)
        if alive >= 4:
            import ctypes
            MB_YESNO, MB_ICONQUESTION = 0x4, 0x20
            MB_TOPMOST, MB_SETFOREGROUND = 0x40000, 0x10000
            text = ("已经有一个「极巨大冒险助手」在运行。\n\n"
                    "是否关闭它并重新启动？\n"
                    "（选「否」= 只打开现有窗口）")
            ret = ctypes.windll.user32.MessageBoxW(
                None, text, "极巨大冒险助手",
                MB_YESNO | MB_ICONQUESTION | MB_TOPMOST | MB_SETFOREGROUND)
            if int(ret) != 6:       # IDYES
                print(" 已有实例在运行，这次只打开窗口。")
                _open_window(url)
                return
            print(" 正在关闭已有实例…")
            try:
                import urllib.request
                req = urllib.request.Request(
                    f"http://127.0.0.1:{PORT}/api/quit", data=b"[]",
                    headers={"Content-Type": "application/json"}, method="POST")
                urllib.request.urlopen(req, timeout=3).read()
            except Exception:  # noqa: BLE001
                pass
            for _ in range(40):        # 最多等 20 秒
                if not _server_alive(PORT):
                    break
                time.sleep(0.5)
            if _server_alive(PORT):
                _kill_other_instances()
                time.sleep(1.5)
            print(" 旧实例已关闭，继续启动。")
        print(" 端口被占但服务不应答（多半是上一个实例刚退出），继续启动。")
    _cleanup_owned_children()

    # 先把窗口弹出来（里面放一个启动画面），后台再慢慢把 Api/服务准备好
    SPLASH = """<!doctype html><html><head><meta charset="utf-8"><style>
      *{box-sizing:border-box}
      html,body{height:100%;margin:0;background:#f4f5f7;color:#171b22;
        font:14px/1.5 "Microsoft YaHei UI","Segoe UI",sans-serif;overflow:hidden}
      .shell{position:absolute;inset:0;filter:blur(1.6px);opacity:.72;transform:scale(1.012);pointer-events:none}
      .top{height:74px;display:flex;align-items:center;gap:14px;padding:0 26px;background:#fff;border-bottom:1px solid #e7e9ee}
      .brand{width:34px;height:34px;border-radius:50%;background:#171b22}
      .wm{width:150px;height:13px;border-radius:5px;background:#1b2029}
      .wm2{width:230px;height:38px;border-radius:8px;background:#fff;border:1px solid #e5e7ec}
      .tabs{display:flex;gap:8px;margin-left:14px}
      .tab{width:92px;height:38px;border-radius:7px;background:#fff;border:1px solid #e5e7ec}
      .tab.on{background:#171b22;border-color:#171b22}
      .body{padding:30px 34px;display:grid;grid-template-columns:1.45fr .9fr;gap:18px}
      .left,.right{display:flex;flex-direction:column;gap:14px}
      .hero{height:240px;border-radius:12px;background:#fff;border:1px solid #e8eaf0}
      .row{display:flex;gap:12px}
      .card{height:118px;flex:1;border-radius:10px;background:#fff;border:1px solid #e8eaf0}
      .line{height:12px;border-radius:5px;background:#dfe3ea;margin:14px 18px;width:42%}
      .line.s{width:28%;background:#e9ecf1}
      .big{height:54px;border-radius:10px;background:#2f6bc4;margin:16px 18px;width:64%}
      .loading{position:absolute;left:50%;top:50%;transform:translate(-50%,-50%);
        width:220px;padding:18px 20px;border-radius:14px;background:rgba(255,255,255,.94);
        box-shadow:0 12px 40px rgba(18,24,35,.16),inset 0 0 0 1px rgba(20,24,32,.06);
        text-align:center;backdrop-filter:blur(8px)}
      .loading b{font-size:13px;font-weight:800;letter-spacing:.5px}
      .loading span{display:block;margin-top:5px;color:#8a919d;font-size:11px}
      .bar{height:3px;margin-top:14px;border-radius:3px;background:#e6e9ef;overflow:hidden}
      .bar i{display:block;width:38%;height:100%;border-radius:3px;background:#2f6bc4;
        animation:run 1.1s ease-in-out infinite}
      @keyframes run{0%{transform:translateX(-100%)}100%{transform:translateX(350%)}}
    </style></head><body>
      <div class="shell">
        <div class="top"><div class="brand"></div><div class="wm"></div><div class="wm2"></div>
          <div class="tabs"><div class="tab on"></div><div class="tab"></div></div>
        </div>
        <div class="body">
          <div class="left"><div class="hero"><div class="line"></div><div class="line s"></div><div class="big"></div></div>
            <div class="row"><div class="card"></div><div class="card"></div></div></div>
          <div class="right"><div class="card"></div><div class="card"></div><div class="card"></div></div>
        </div>
      </div>
      <div class="loading"><b>正在启动…</b><span>正在准备界面与设备</span><div class="bar"><i></i></div></div>
    </body></html>"""

    state: dict[str, object] = {"api": None, "window": None, "server": None}
    try:
        import webview

        window = webview.create_window(WINDOW_TITLE, html=SPLASH, width=1217, height=877,
                                       min_size=(420, 300))
        state["window"] = window
        globals()["_APP_WINDOW"] = window
        try:
            window.events.resized += lambda *_: _clamp_window(window)
        except Exception:
            pass

        def boot() -> None:
            try:
                api = Api()
                flask_app = create_app(api)
                from werkzeug.serving import make_server
                server = make_server("127.0.0.1", PORT, flask_app, threaded=True)
                threading.Thread(target=server.serve_forever, daemon=True, name="http-server").start()
                for _ in range(80):
                    if _port_open(PORT):
                        break
                    time.sleep(0.1)
                state["api"] = api
                state["server"] = server
                api.log("warn", f"版本 {APP_VERSION} · 铁律：神兽闪=退出/停止等你处理；神兽未闪=绝不带走；过载先保护暂歇")
                api.start_guard()
                threading.Thread(target=_auto_storage_purge, args=(api,), daemon=True,
                                 name="storage-purge").start()
                threading.Thread(target=api.restart_watch, daemon=True, name="restart-watch").start()
                time.sleep(0.25)                          # 让启动画面先画一帧，不等事件
                window.load_url(url)
            except Exception as exc:  # noqa: BLE001
                print(f"[error] 启动失败：{exc}", flush=True)
                try:
                    window.load_html(f"<h2 style='font-family:sans-serif'>启动失败</h2><pre>{exc}</pre>")
                except Exception:  # noqa: BLE001
                    pass

        threading.Thread(target=boot, daemon=True, name="boot").start()

        print("=" * 58, flush=True)
        print("  极巨大冒险助手", flush=True)
        print(f"  界面地址  {url}", flush=True)
        print("  关掉窗口 = 停掉采集/手柄/开房并退出。", flush=True)
        print("=" * 58, flush=True)

        webview.start(gui="edgechromium", debug=False, private_mode=False,
                      storage_path=str(paths.webview_dir()),
                      func=_apply_window_icon, args=(window,))
        api = state.get("api")
        if api is not None:
            api._shutdown("窗口已关闭")
        os._exit(0)
    except ImportError:
        pass
    except Exception as exc:  # noqa: BLE001 - 没有 WebView2 就退回 Edge 窗口
        print(f"[warn] 独立窗口启动失败，改用 Edge 窗口：{exc}", flush=True)

    # 后台其实已经起来了：只补一个 Edge 窗口，别再建第二个 Api
    existing_api, existing_server = state.get("api"), state.get("server")
    if existing_api is not None and existing_server is not None:
        _open_window(url)
        try:
            existing_server.serve_forever()
        except KeyboardInterrupt:
            existing_api._shutdown("Ctrl+C")
        return

    api = Api()
    flask_app = create_app(api)
    from werkzeug.serving import make_server
    server = make_server("127.0.0.1", PORT, flask_app, threaded=True)
    threading.Thread(target=server.serve_forever, daemon=True, name="http-server").start()
    _open_window(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        api._shutdown("Ctrl+C")
    return
    _cleanup_owned_children()
    api = Api()
    app = create_app(api)

    # 自己起服务（不阻塞），窗口用 pywebview 开成真正的原生窗口
    from werkzeug.serving import make_server
    server = make_server("127.0.0.1", PORT, app, threaded=True)
    threading.Thread(target=server.serve_forever, daemon=True, name="http-server").start()
    for _ in range(60):
        if _port_open(PORT):
            break
        time.sleep(0.1)

    print("=" * 58, flush=True)
    print("  极巨大冒险助手", flush=True)
    print(f"  界面地址  {url}", flush=True)
    print("  关掉窗口 = 停掉采集/手柄/开房并退出。", flush=True)
    print("  运行日志在界面「运行」页，这里只留启动信息和错误。", flush=True)
    print("=" * 58, flush=True)

    try:
        import webview

        webview.create_window(WINDOW_TITLE, url, width=1217, height=877,
                              min_size=(1180, 760))
        # edgechromium = 系统 WebView2，和 Edge 同内核；private_mode=False 让主题设置能记住
        webview.start(gui="edgechromium", debug=False, private_mode=False,
                      storage_path=str(paths.webview_dir()),
                      func=_apply_window_icon, args=(window,))
        api._shutdown("窗口已关闭")      # start() 返回 = 窗口关了，停后台再退出
    except Exception as exc:  # noqa: BLE001 - 没有 WebView2 就退回 Edge 窗口
        print(f"[warn] 独立窗口启动失败，改用 Edge 窗口：{exc}", flush=True)
        _open_window(url)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            api._shutdown("Ctrl+C")


if __name__ == "__main__":
    main()
