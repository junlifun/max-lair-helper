# -*- coding: utf-8 -*-
"""安装版在线更新。

- 最近 3 个版本之间：优先下载体积很小的 app-only ZIP，覆盖程序文件后重启。
- 更旧版本、runtime 变了、或增量包不可用：自动回退到完整 Setup.exe。
- 增量更新前会备份程序目录；覆盖失败自动恢复，再启动旧版。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable

from . import paths

OWNER = "junlifun"
REPO = "max-lair-helper"
MANIFEST = f"https://github.com/{OWNER}/{REPO}/releases/latest/download/update.json"
UA = "MaxLairHelper-Updater/0.2.0"

APP_ITEMS = ("app.py", "launcher.py", "README.md", "LICENSE", "LICENSES.md", "AGENTS.md",
             "requirements.txt", "requirements-host.txt", "core", "ui", "resources", "docs",
             "vendor/pokeldn/bin/swsh_host.py")


class UpdateCancelled(Exception):
    """用户暂停后选择停止更新。"""


def _friendly_error(exc: Exception) -> str:
    """把 GitHub 连接问题转成用户能看懂的提示，避免把浏览器终止信号当原因。"""
    text = str(exc).strip() or exc.__class__.__name__
    reason = getattr(exc, "reason", None)
    lower = text.lower()
    if isinstance(exc, TimeoutError) or isinstance(reason, TimeoutError) or "timed out" in lower:
        return "连接 GitHub 超时，请检查网络后重试"
    if isinstance(exc, urllib.error.HTTPError):
        return f"GitHub 返回 HTTP {exc.code}，请稍后重试"
    if isinstance(exc, urllib.error.URLError):
        return "无法连接 GitHub，请检查网络后重试"
    return text[:200]


def _ver(value: str) -> tuple[int, int, int, int, int]:
    """版本排序，支持本地测试版后缀。

    0.3.16-v1 < 0.3.16-v2 < 0.3.16 < 0.3.17
    测试版是正式版之前的构建；正式版可以覆盖同号的测试版。
    """
    raw = str(value).strip().lower().lstrip("v")
    m = re.match(r"^(\d+(?:\.\d+)*)(?:-v(\d+))?$", raw)
    if not m:
        nums = [int(x) for x in re.findall(r"\d+", raw)[:3]]
    else:
        nums = [int(x) for x in m.group(1).split(".")]
        beta = m.group(2)
        while len(nums) < 3:
            nums.append(0)
        if beta is not None:
            return nums[0], nums[1], nums[2], 0, int(beta)
        return nums[0], nums[1], nums[2], 1, 0
    while len(nums) < 3:
        nums.append(0)
    return nums[0], nums[1], nums[2], 1, 0


def ps_quote(value: str) -> str:
    return "'" + str(value).replace("'", "''") + "'"


class Updater:
    def __init__(self, current_version: str, log: Callable[..., Any] | None = None):
        self.current = str(current_version)
        self.log = log or (lambda *a, **k: None)
        self._lock = threading.RLock()
        self._worker: threading.Thread | None = None
        self.on_shutdown: Callable[[str], Any] | None = None
        self._pause_gate = threading.Event()
        self._pause_gate.set()
        self._cancel = threading.Event()
        self._state: dict[str, Any] = {"status": "idle", "error": "", "latest": "",
                                       "notes": "", "asset": None, "progress": 0,
                                       "mode": "full", "incremental": False, "size": 0,
                                       "paused": False}

    def status(self) -> dict[str, Any]:
        with self._lock:
            return {"ok": True, "installed": paths.is_installed(),
                    "current": self.current, **self._state}

    def _runtime_id(self) -> str:
        """runtime 指纹。build 时写入 runtime/.runtime-id；老版本回退到 Python 版本。"""
        p = paths.app_dir() / "runtime" / ".runtime-id"
        if p.is_file():
            try:
                return p.read_text(encoding="utf-8").strip()
            except OSError:
                pass
        return f"py{sys.version_info.major}{sys.version_info.minor}"

    def _manifest(self) -> dict[str, Any]:
        # GitHub Release 资产会被 CDN 缓存；加时间戳避免刚发布的 update.json 仍读到旧版本。
        url = f"{MANIFEST}?t={int(time.time())}"
        req = urllib.request.Request(url, headers={"User-Agent": UA})
        # 国内访问 GitHub release 重定向链路经常需要十几秒，给足时间。
        with urllib.request.urlopen(req, timeout=30) as resp:
            if resp.status != 200:
                raise RuntimeError(f"HTTP {resp.status}")
            raw = resp.read(1024 * 1024)
        data = json.loads(raw.decode("utf-8"))
        if not isinstance(data, dict) or not data.get("version"):
            raise RuntimeError("update.json 格式不对")
        return data

    def _choose(self, data: dict[str, Any]) -> tuple[str, dict[str, Any]]:
        """返回 (mode, asset)。只有最近 3 个版本且 runtime 一致才走增量。"""
        setup = ((data.get("assets") or {}).get("setup") or {})
        if not setup.get("url"):
            raise RuntimeError("update.json 里没有 setup 资产")
        inc = data.get("incremental")
        if not isinstance(inc, dict):
            return "full", setup
        asset = inc.get("asset") or {}
        if not isinstance(asset, dict) or not asset.get("url"):
            return "full", setup
        allowed = [str(x).strip().lstrip("v") for x in (inc.get("from") or [])]
        if str(self.current).strip().lstrip("v") not in allowed:
            return "full", setup
        runtime = str(inc.get("runtime") or "").strip()
        if not runtime or runtime != self._runtime_id():
            return "full", setup
        return "incremental", asset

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
                                        "error": "", "notes": "", "asset": None,
                                        "mode": "full", "incremental": False, "size": 0})
                return {"ok": True, "has_update": False, "latest": latest,
                        "current": self.current}
            mode, asset = self._choose(data)
            size = int(asset.get("size") or 0)
            with self._lock:
                self._state.update({"status": "available", "latest": latest,
                                    "notes": str(data.get("notes") or ""), "error": "",
                                    "asset": asset, "mode": mode,
                                    "incremental": mode == "incremental", "size": size})
            return {"ok": True, "has_update": True, "latest": latest,
                    "current": self.current, "notes": self._state["notes"],
                    "setup": asset, "mode": mode, "size": size}
        except Exception as exc:  # noqa: BLE001
            message = _friendly_error(exc)
            with self._lock:
                self._state.update({"status": "error", "error": message})
            return {"ok": False, "error": message, "current": self.current}

    def install(self) -> dict[str, Any]:
        if not paths.is_installed():
            return {"ok": False, "error": "便携版不支持在线更新"}
        with self._lock:
            if self._worker and self._worker.is_alive():
                return {"ok": False, "error": "更新已在下载/安装中"}
            asset = self._state.get("asset")
            if not asset:
                return {"ok": False, "error": "请先检查更新"}
            mode = str(self._state.get("mode") or "full")
            self._cancel.clear()
            self._pause_gate.set()
            self._state.update({"status": "downloading", "progress": 0, "error": "", "paused": False})
            self._worker = threading.Thread(target=self._run_install, args=(asset, mode),
                                            daemon=True, name="updater")
            self._worker.start()
        return {"ok": True}

    def pause(self) -> dict[str, Any]:
        with self._lock:
            if not (self._worker and self._worker.is_alive()):
                return {"ok": False, "error": "当前没有正在下载的更新"}
            if self._state.get("status") != "downloading":
                return {"ok": False, "error": "当前状态不能暂停"}
            self._pause_gate.clear()
            self._state.update({"status": "paused", "paused": True})
        return {"ok": True, **self.status()}

    def resume(self) -> dict[str, Any]:
        with self._lock:
            if not (self._worker and self._worker.is_alive()):
                return {"ok": False, "error": "当前没有暂停的更新"}
            if self._state.get("status") != "paused":
                return {"ok": False, "error": "当前状态不能继续"}
            self._pause_gate.set()
            self._state.update({"status": "downloading", "paused": False})
        return {"ok": True, **self.status()}

    def cancel(self) -> dict[str, Any]:
        with self._lock:
            if not (self._worker and self._worker.is_alive()):
                return {"ok": False, "error": "当前没有正在下载的更新"}
            self._cancel.set()
            self._pause_gate.set()
            self._state.update({"status": "cancelling", "paused": False})
        return {"ok": True, **self.status()}

    def _download(self, asset: dict[str, Any]) -> Path:
        url = str(asset.get("url") or "")
        name = str(asset.get("name") or "MaxLairHelper-update.bin")
        tmp = Path(os.environ.get("TEMP", str(Path.home()))) / name
        part = tmp.with_suffix(tmp.suffix + ".part")
        part.parent.mkdir(parents=True, exist_ok=True)
        req = urllib.request.Request(url, headers={"User-Agent": UA})
        with urllib.request.urlopen(req, timeout=60) as resp, open(part, "wb") as fh:
            total = int(resp.headers.get("Content-Length") or 0)
            got = 0
            while True:
                if self._cancel.is_set():
                    raise UpdateCancelled()
                self._pause_gate.wait(timeout=0.3)
                if self._cancel.is_set():
                    raise UpdateCancelled()
                if not self._pause_gate.is_set():
                    continue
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
        return tmp

    def _run_install(self, asset: dict[str, Any], mode: str) -> None:
        try:
            tmp = self._download(asset)
            with self._lock:
                self._state.update({"status": "installing", "progress": 100})
            try:
                import json as _json
                marker = paths.data_dir() / "update_pending.json"
                marker.parent.mkdir(parents=True, exist_ok=True)
                marker.write_text(_json.dumps({
                    "version": str(self._state.get("latest") or ""),
                    "mode": mode,
                    "from": self.current,
                }, ensure_ascii=False), encoding="utf-8")
            except OSError:
                pass
            app = paths.app_dir() / "极巨大冒险助手.exe"
            if not app.is_file():
                app = paths.app_dir() / "MaxLairHelper.exe"
            if mode == "incremental":
                self._launch_incremental(tmp, app.parent)
            else:
                self._launch_setup(tmp, app.parent)
            # 安装器会等父进程退出后再启动；这里先正常停掉采集/手柄/开房，
            # 避免旧实例硬退出留下子进程占文件，安装器只能回滚。
            cb = self.on_shutdown
            if cb is not None:
                try:
                    cb("更新安装")
                except Exception:
                    pass
            time.sleep(3)
            os._exit(0)
        except UpdateCancelled:
            with self._lock:
                self._state.update({"status": "available", "progress": 0, "error": "", "paused": False})
            try:
                self.log("info", "更新下载已停止")
            except Exception:  # noqa: BLE001
                pass
        except Exception as exc:  # noqa: BLE001
            with self._lock:
                self._state.update({"status": "error", "error": str(exc)[:200]})
            try:
                self.log("warn", f"更新失败：{exc}")
            except Exception:  # noqa: BLE001
                pass

    def _launch_setup(self, tmp: Path, app_dir: Path) -> None:
        script = Path(os.environ.get("TEMP", str(Path.home()))) / "maxlair_update.ps1"
        script.write_text(
            "$parentPid = " + str(os.getpid()) + "\n" +
            "while (Get-Process -Id $parentPid -ErrorAction SilentlyContinue) { Start-Sleep -Milliseconds 300 }\n" +
            "Start-Process -FilePath " + ps_quote(str(tmp)) +
            " -ArgumentList '/SILENT','/SUPPRESSMSGBOXES','/NORESTART',('/DIR=' + " +
            ps_quote(str(app_dir)) + ") -Wait\n" +
            "$dir = " + ps_quote(str(app_dir)) + "\n" +
            "$py = Join-Path (Join-Path $dir 'runtime') 'pythonw.exe'\n" +
            "if (Test-Path $py) { Start-Process -FilePath $py -ArgumentList (Join-Path $dir 'app.py') -WorkingDirectory $dir }\n" +
            "Remove-Item -LiteralPath $PSCommandPath -Force -ErrorAction SilentlyContinue\n",
            encoding="utf-8-sig",
        )
        self._spawn_helper(script)

    def _launch_incremental(self, tmp: Path, app_dir: Path) -> None:
        """解压 app ZIP，备份旧程序文件，失败回滚，然后重启。"""
        script = Path(os.environ.get("TEMP", str(Path.home()))) / "maxlair_update_app.ps1"
        items = "@(" + ",".join(ps_quote(x) for x in APP_ITEMS) + ")"
        script.write_text(
            "$parentPid = " + str(os.getpid()) + "\n" +
            "while (Get-Process -Id $parentPid -ErrorAction SilentlyContinue) { Start-Sleep -Milliseconds 300 }\n" +
            "$ErrorActionPreference = 'Stop'\n" +
            "$dir = " + ps_quote(str(app_dir)) + "\n" +
            "$zip = " + ps_quote(str(tmp)) + "\n" +
            "$tmp = Join-Path $env:TEMP ('maxlair_inc_' + [guid]::NewGuid().ToString('N'))\n" +
            "$bak = Join-Path $env:TEMP ('maxlair_bak_' + [guid]::NewGuid().ToString('N'))\n" +
            "$items = " + items + "\n" +
            "try {\n" +
            "  Expand-Archive -LiteralPath $zip -DestinationPath $tmp -Force\n" +
            "  $root = Get-ChildItem $tmp -Directory | Select-Object -First 1\n" +
            "  if (-not $root) { throw 'ZIP 内没有程序目录' }\n" +
            "  New-Item -ItemType Directory -Path $bak -Force | Out-Null\n" +
            "  foreach ($n in $items) { $p = Join-Path $dir $n; if (Test-Path $p) { $bp = Join-Path $bak $n; $bparent = Split-Path $bp -Parent; if (-not (Test-Path $bparent)) { New-Item -ItemType Directory -Path $bparent -Force | Out-Null }; Copy-Item -LiteralPath $p -Destination $bp -Recurse -Force } }\n" +
            "  Copy-Item -Path (Join-Path $root.FullName '*') -Destination $dir -Recurse -Force\n" +
            "} catch {\n" +
            "  if (Test-Path $bak) { Copy-Item -Path (Join-Path $bak '*') -Destination $dir -Recurse -Force }\n" +
            "}\n" +
            "$py = Join-Path $dir 'runtime\\pythonw.exe'\n" +
            "if (Test-Path $py) { Start-Process -FilePath $py -ArgumentList (Join-Path $dir 'app.py') -WorkingDirectory $dir }\n" +
            "Remove-Item -LiteralPath $tmp,$bak,$zip -Recurse -Force -ErrorAction SilentlyContinue\n" +
            "Remove-Item -LiteralPath $PSCommandPath -Force -ErrorAction SilentlyContinue\n",
            encoding="utf-8-sig",
        )
        self._spawn_helper(script)

    @staticmethod
    def _spawn_helper(script: Path) -> None:
        flags = 0
        if os.name == "nt":
            flags = 0x00000008 | 0x00000200
        subprocess.Popen(
            ["cmd.exe", "/c", "start", "", "/min", "powershell.exe",
             "-NoProfile", "-WindowStyle", "Hidden", "-ExecutionPolicy", "Bypass",
             "-File", str(script)],
            close_fds=True, creationflags=flags,
        )
