# -*- coding: utf-8 -*-
"""安装版在线更新：GitHub Release 的 update.json + 完整 Setup.exe。

只做完整包更新（不做增量、暂停续传、回滚）；便携版不启用。
"""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import threading
import time
import urllib.request
from pathlib import Path
from typing import Any, Callable

from . import paths

OWNER = "junlifun"
REPO = "max-lair-helper"
MANIFEST = f"https://github.com/{OWNER}/{REPO}/releases/latest/download/update.json"
UA = "MaxLairHelper-Updater/0.1.0"


def _ver(value: str) -> tuple[int, ...]:
    out = []
    for part in str(value).strip().lstrip("v").split("."):
        try:
            out.append(int("".join(ch for ch in part if ch.isdigit()) or 0))
        except ValueError:
            out.append(0)
    return tuple(out)


def ps_quote(value: str) -> str:
    return "'" + str(value).replace("'", "''") + "'"


class Updater:
    def __init__(self, current_version: str, log: Callable[..., Any] | None = None):
        self.current = str(current_version)
        self.log = log or (lambda *a, **k: None)
        self._lock = threading.RLock()
        self._worker: threading.Thread | None = None
        self._state: dict[str, Any] = {"status": "idle", "error": "", "latest": "",
                                       "notes": "", "asset": None, "progress": 0}

    def status(self) -> dict[str, Any]:
        with self._lock:
            return {"ok": True, "installed": paths.is_installed(),
                    "current": self.current, **self._state}

    def _manifest(self) -> dict[str, Any]:
        req = urllib.request.Request(MANIFEST, headers={"User-Agent": UA})
        with urllib.request.urlopen(req, timeout=15) as resp:
            if resp.status != 200:
                raise RuntimeError(f"HTTP {resp.status}")
            raw = resp.read(1024 * 1024)
        data = json.loads(raw.decode("utf-8"))
        if not isinstance(data, dict) or not data.get("version"):
            raise RuntimeError("update.json 格式不对")
        return data

    def check(self) -> dict[str, Any]:
        if not paths.is_installed():
            return {"ok": False, "error": "便携版不支持在线更新，请手动下载新版压缩包",
                    **self.status()}
        try:
            data = self._manifest()
            latest = str(data.get("version") or "")
            if _ver(latest) <= _ver(self.current):
                with self._lock:
                    self._state.update({"status": "up_to_date", "latest": latest,
                                        "error": "", "notes": "", "asset": None})
                return {"ok": True, "has_update": False, "latest": latest,
                        "current": self.current}
            setup = ((data.get("assets") or {}).get("setup") or {})
            if not setup.get("url"):
                raise RuntimeError("update.json 里没有 setup 资产")
            with self._lock:
                self._state.update({"status": "available", "latest": latest,
                                    "notes": str(data.get("notes") or ""),
                                    "error": "", "asset": setup})
            return {"ok": True, "has_update": True, "latest": latest,
                    "current": self.current, "notes": self._state["notes"],
                    "setup": setup}
        except Exception as exc:  # noqa: BLE001
            with self._lock:
                self._state.update({"status": "error", "error": str(exc)[:200]})
            return {"ok": False, "error": str(exc)[:200], "current": self.current}

    def install(self) -> dict[str, Any]:
        if not paths.is_installed():
            return {"ok": False, "error": "便携版不支持在线更新"}
        with self._lock:
            if self._worker and self._worker.is_alive():
                return {"ok": False, "error": "更新已在下载/安装中"}
            asset = self._state.get("asset")
            if not asset:
                return {"ok": False, "error": "请先检查更新"}
            self._state.update({"status": "downloading", "progress": 0, "error": ""})
            self._worker = threading.Thread(target=self._run_install, args=(asset,),
                                            daemon=True, name="updater")
            self._worker.start()
        return {"ok": True}

    def _run_install(self, asset: dict[str, Any]) -> None:
        try:
            url = str(asset.get("url") or "")
            name = str(asset.get("name") or "MaxLairHelper-Setup.exe")
            tmp = Path(os.environ.get("TEMP", str(Path.home()))) / name
            part = tmp.with_suffix(tmp.suffix + ".part")
            part.parent.mkdir(parents=True, exist_ok=True)
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=60) as resp, open(part, "wb") as fh:
                total = int(resp.headers.get("Content-Length") or 0)
                got = 0
                while True:
                    chunk = resp.read(256 * 1024)
                    if not chunk:
                        break
                    fh.write(chunk)
                    got += len(chunk)
                    if total:
                        with self._lock:
                            self._state["progress"] = min(99, int(got * 100 / total))
            size = int(asset.get("size") or 0)
            if size and part.stat().st_size != size:
                raise RuntimeError("下载大小校验失败")
            sha = str(asset.get("sha256") or "").lower()
            if sha:
                h = hashlib.sha256()
                with open(part, "rb") as fh:
                    for chunk in iter(lambda: fh.read(1024 * 1024), b""):
                        h.update(chunk)
                if h.hexdigest().lower() != sha:
                    raise RuntimeError("SHA256 校验失败")
            part.replace(tmp)
            with self._lock:
                self._state.update({"status": "installing", "progress": 100})
            # 用系统 PowerShell 在程序退出后静默安装，再启动新版；
            # 不能由随包 Python 自己等安装，否则 runtime 里的 DLL 会被占用。
            app = paths.app_dir() / "极巨大冒险助手.exe"
            if not app.is_file():
                app = paths.app_dir() / "MaxLairHelper.exe"
            script = Path(os.environ.get("TEMP", str(Path.home()))) / "maxlair_update.ps1"
            script.write_text(
                "$parentPid = " + str(os.getpid()) + "\n" +
                "while (Get-Process -Id $parentPid -ErrorAction SilentlyContinue) { Start-Sleep -Milliseconds 300 }\n" +
                "Start-Process -FilePath " + ps_quote(str(tmp)) +
                " -ArgumentList '/SILENT','/SUPPRESSMSGBOXES','/NORESTART','/CLOSEAPPLICATIONS',('/DIR=' + " +
                ps_quote(str(app.parent)) + ") -Wait\n" +
                "$dir = " + ps_quote(str(app.parent)) + "\n" +
                "$py = Join-Path (Join-Path $dir 'runtime') 'pythonw.exe'\n" +
                "if (Test-Path $py) { Start-Process -FilePath $py -ArgumentList (Join-Path $dir 'app.py') -WorkingDirectory $dir }\n" +
                "Remove-Item -LiteralPath $PSCommandPath -Force -ErrorAction SilentlyContinue\n",
                encoding="utf-8-sig",
            )
            flags = 0
            if os.name == "nt":
                flags = 0x00000008 | 0x00000200  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
            # 通过 cmd start 再脱离一层，避免父进程退出时子进程还没被调度
            subprocess.Popen(
                ["cmd.exe", "/c", "start", "", "/min", "powershell.exe",
                 "-NoProfile", "-WindowStyle", "Hidden", "-ExecutionPolicy", "Bypass",
                 "-File", str(script)],
                close_fds=True, creationflags=flags,
            )
            time.sleep(3)
            os._exit(0)
        except Exception as exc:  # noqa: BLE001
            with self._lock:
                self._state.update({"status": "error", "error": str(exc)[:200]})
            try:
                self.log("warn", f"更新失败：{exc}")
            except Exception:  # noqa: BLE001
                pass
