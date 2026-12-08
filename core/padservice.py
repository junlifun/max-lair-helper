# -*- coding: utf-8 -*-
"""拉起 / 停止 pokeldn 的手柄服务（pokeldn.pad.service）。

为什么不是直接连板子：
    BLE 配对、8 字节 HID 报文、经典板的串口回退，全在 pokeldn 里（vendor/pokeldn/
    pokeldn/pad/{link,serial_link,service}.py）。本程序只做 47800 端口的客户端
    （core/pad.py），所以「工具连板子」实际上是「工具连服务、服务连板子」。

    服务可以独立跑：`.venv\\Scripts\\python.exe -m pokeldn.pad.service`，
    不需要开 pokeldn 桌面端。这个模块负责把它拉起来、收日志、停掉。
"""
from __future__ import annotations

import os
import socket
import subprocess
import threading
import time
from pathlib import Path
from typing import Any

from . import settings as settings_mod

HOST = "127.0.0.1"
PORT = 47800


class PadService:
    def __init__(self, log_cb=None):
        self._proc: subprocess.Popen | None = None
        self._reader: threading.Thread | None = None
        self._lines: list[str] = []
        self._lock = threading.RLock()
        self.log_cb = log_cb
        self.last_error = ""
        self.started_at = 0.0
        self.owned = False
        self._start_lock = threading.Lock()   # 防止自动启动和按钮同时拉起两个服务          # True = 这个进程是我们拉起来的，停的时候可以杀

    # ---------- 状态 ----------
    @property
    def running(self) -> bool:
        return bool(self._proc is not None and self._proc.poll() is None)

    def port_open(self) -> bool:
        """47800 上有没有人在听（pokeldn 桌面端 / 我们拉起的服务 / 别的实例）。"""
        try:
            with socket.create_connection((HOST, PORT), timeout=0.4):
                return True
        except OSError:
            return False

    def status(self) -> dict[str, Any]:
        return {
            "running": self.running,
            "owned": self.owned,
            "port_open": self.port_open(),
            "pid": self._proc.pid if self.running else None,
            "error": self.last_error,
            "elapsed": round(time.time() - self.started_at, 1) if self.running else 0,
        }

    def logs(self, count: int = 80) -> list[str]:
        with self._lock:
            return self._lines[-count:]

    def _log(self, line: str) -> None:
        with self._lock:
            self._lines.append(line)
            if len(self._lines) > 600:
                del self._lines[:-300]
        if self.log_cb:
            self.log_cb(line)

    # ---------- 起停 ----------
    def start(self) -> tuple[bool, str]:
        """返回 (ok, 说明)。已经有人在听就算成功（复用别人的服务）。"""
        with self._start_lock:
            return self._start_locked()

    @staticmethod
    def _kill_stale() -> None:
        """清掉残留的服务进程（主程序被强杀后会留下，越积越多）。"""
        try:
            from .proc import kill_python
            kill_python("pokeldn.pad.service")
        except Exception:  # noqa: BLE001
            pass

    def _start_locked(self) -> tuple[bool, str]:
        # 自己拉起的服务还活着 → 直接复用，绝不再起第二个（两个服务会抢 COM5/板子）
        if self.running:
            return True, ""
        if self.port_open():
            if not self.running:
                self.owned = False
                return True, "47800 上已有服务在跑（pokeldn 桌面端或别的实例），直接复用"
            return True, ""

        self._kill_stale()      # 端口没开：先清掉残留进程，再拉起一个
        settings = settings_mod.load()
        repo = settings_mod.repo_path(settings)
        python = settings_mod.python_exe(settings)
        module = repo / "pokeldn" / "pad" / "service.py"
        if not module.is_file():
            self.last_error = f"找不到 {module}，vendor/pokeldn 不完整"
            return False, self.last_error
        if not Path(python).is_file():
            self.last_error = f"解释器不存在：{python}"
            return False, self.last_error

        env = os.environ.copy()
        env.setdefault("PYTHONIOENCODING", "utf-8")
        env.setdefault("PYTHONUNBUFFERED", "1")
        env.setdefault("PYTHONUTF8", "1")
        try:
            cmd = [python, "-u", "-m", "pokeldn.pad.service"]
            pad_serial = str((settings.get("pad") or {}).get("serial_port") or "").strip()
            if pad_serial:
                cmd += ["--serial", pad_serial]
            else:
                # 没有单独的手柄串口 = 手柄走蓝牙；绝不扫串口，避免抢占开房板的 COM5
                cmd += ["--no-serial"]
            self._proc = subprocess.Popen(
                cmd,
                cwd=str(repo), stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True, encoding="utf-8", errors="replace", bufsize=1, env=env,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except OSError as exc:
            self.last_error = f"启动失败：{exc}"
            return False, self.last_error

        self.owned = True
        self.started_at = time.time()
        self.last_error = ""
        self._log(f"[padservice] 已拉起：{python} -m pokeldn.pad.service")
        self._reader = threading.Thread(target=self._read, daemon=True, name="pad-svc-log")
        self._reader.start()
        return True, ""

    def _read(self) -> None:
        proc = self._proc
        if proc is None or proc.stdout is None:
            return
        try:
            for line in proc.stdout:
                self._log(line.rstrip())
        except OSError:
            pass
        code = proc.poll()
        self._log(f"[padservice] 进程结束，返回码 {code}")

    def stop(self) -> None:
        proc, self._proc = self._proc, None
        if proc is None:
            return
        if not self.owned:
            return
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=4)
                self._log("[padservice] 已停止")
            except subprocess.TimeoutExpired:
                proc.kill()
                self._log("[padservice] 超时，已强制结束")
        self.owned = False
        self._reader = None
