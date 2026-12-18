# -*- coding: utf-8 -*-
"""安装版在线更新。

- 最近 3 个版本之间：优先下载体积很小的 app-only ZIP，覆盖程序文件后重启。
- 更旧版本、runtime 变了、或增量包不可用：自动回退到完整 Setup.exe。
- 下载有限次重试，复用 .part 并用 HTTP Range 续传；完成后校验大小和 SHA256。
- 增量更新前会备份程序目录；覆盖失败自动恢复，再启动旧版。
"""
from __future__ import annotations

import hashlib
import http.client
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


class _RetryDownload(Exception):
    """本次下载尝试可以安全重试。"""


class _RestartDownload(_RetryDownload):
    """不能沿用旧的部分文件，需要丢弃后从头下载。"""


class _IncompleteDownload(_RetryDownload):
    """连接提前结束，但已写入的部分文件仍可续传。"""


# 只影响下载阶段；检查更新仍然保持后端 30 秒、前端 45 秒。
DOWNLOAD_READ_TIMEOUT = 60.0
DOWNLOAD_MAX_ATTEMPTS = 5
DOWNLOAD_BACKOFF_SECONDS = (1.0, 2.0, 4.0, 8.0)


def _friendly_error(exc: Exception) -> str:
    """把 GitHub 连接问题转成用户能看懂的提示，避免把浏览器终止信号当原因。"""
    text = str(exc).strip() or exc.__class__.__name__
    reason = getattr(exc, "reason", None)
    lower = text.lower()
    if isinstance(exc, _RetryDownload):
        return text[:200]
    if isinstance(exc, TimeoutError) or isinstance(reason, TimeoutError) or "timed out" in lower:
        return "连接 GitHub 超时，请检查网络后重试"
    if isinstance(exc, urllib.error.HTTPError):
        return f"GitHub 返回 HTTP {exc.code}，请稍后重试"
    if isinstance(exc, urllib.error.URLError):
        return "无法连接 GitHub，请检查网络后重试"
    if isinstance(exc, (ConnectionError, http.client.HTTPException)):
        return "下载连接中断，请稍后重试"
    return text[:200]


def _is_transient_download_error(exc: Exception) -> bool:
    """只有网络抖动、服务端暂时错误和可重启的下载校验才自动重试。"""
    if isinstance(exc, _RetryDownload):
        return True
    if isinstance(exc, urllib.error.HTTPError):
        return exc.code in (408, 425, 429, 500, 502, 503, 504)
    return isinstance(exc, (
        TimeoutError, ConnectionError, urllib.error.URLError, http.client.HTTPException,
    ))


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest().lower()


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
        self._download_dir: Path | None = None
        self._state: dict[str, Any] = {"status": "idle", "error": "", "latest": "",
                                       "notes": "", "asset": None, "progress": 0,
                                       "mode": "full", "incremental": False, "size": 0,
                                       "paused": False, "attempt": 0,
                                       "max_attempts": DOWNLOAD_MAX_ATTEMPTS,
                                       "retry_wait": 0, "resumed_from": 0}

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
                                        "mode": "full", "incremental": False, "size": 0,
                                        "attempt": 0, "retry_wait": 0, "resumed_from": 0})
                return {"ok": True, "has_update": False, "latest": latest,
                        "current": self.current}
            mode, asset = self._choose(data)
            size = int(asset.get("size") or 0)
            with self._lock:
                self._state.update({"status": "available", "latest": latest,
                                    "notes": str(data.get("notes") or ""), "error": "",
                                    "asset": asset, "mode": mode,
                                    "incremental": mode == "incremental", "size": size,
                                    "attempt": 0, "retry_wait": 0, "resumed_from": 0})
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
            self._state.update({"status": "downloading", "progress": 0, "error": "",
                                "paused": False, "attempt": 0, "retry_wait": 0,
                                "resumed_from": 0})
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

    def _check_cancel(self) -> None:
        if self._cancel.is_set():
            raise UpdateCancelled()

    def _wait_until_resumed(self) -> None:
        while not self._pause_gate.is_set():
            self._check_cancel()
            self._cancel.wait(0.1)
        self._check_cancel()

    def _sleep_before_retry(self, seconds: float) -> None:
        """可取消、可暂停的重试等待；暂停期间不消耗剩余等待时间。"""
        remaining = max(0.0, float(seconds))
        with self._lock:
            self._state["retry_wait"] = round(remaining, 1)
        while remaining > 0:
            self._check_cancel()
            if not self._pause_gate.is_set():
                self._cancel.wait(0.1)
                continue
            started = time.monotonic()
            if self._cancel.wait(min(0.2, remaining)):
                raise UpdateCancelled()
            if self._pause_gate.is_set():
                remaining = max(0.0, remaining - (time.monotonic() - started))
            with self._lock:
                self._state["retry_wait"] = round(remaining, 1)
        with self._lock:
            self._state["retry_wait"] = 0

    @staticmethod
    def _safe_download_name(asset: dict[str, Any]) -> str:
        raw = str(asset.get("name") or "MaxLairHelper-update.bin")
        raw = raw.replace("\\", "/").rsplit("/", 1)[-1]
        name = re.sub(r"[^A-Za-z0-9._-]+", "_", raw)
        return name if name not in ("", ".", "..") else "MaxLairHelper-update.bin"

    def _download_root(self) -> Path:
        if self._download_dir is not None:
            return Path(self._download_dir)
        return Path(os.environ.get("TEMP", str(Path.home())))

    @staticmethod
    def _discard_partial(part: Path, meta: Path) -> None:
        for p in (part, meta):
            try:
                p.unlink(missing_ok=True)
            except OSError:
                pass

    @staticmethod
    def _write_partial_meta(meta: Path, identity: dict[str, Any]) -> None:
        try:
            meta.write_text(json.dumps(identity, ensure_ascii=False), encoding="utf-8")
        except OSError:
            pass

    def _resume_offset(self, part: Path, meta: Path, identity: dict[str, Any],
                       expected_size: int) -> int:
        """只有清单身份一致、大小合理的旧部分才允许续传；否则丢弃重下。"""
        if not part.is_file():
            self._discard_partial(part, meta)
            return 0
        try:
            saved = json.loads(meta.read_text(encoding="utf-8"))
            size = part.stat().st_size
            if saved != identity or size < 0 or (expected_size and size > expected_size):
                raise ValueError("部分文件与当前更新清单不一致")
            return size
        except (OSError, ValueError):
            self._discard_partial(part, meta)
            return 0

    @staticmethod
    def _finalize_download(tmp: Path, part: Path, meta: Path) -> None:
        part.replace(tmp)
        try:
            meta.unlink(missing_ok=True)
        except OSError:
            pass

    def _download_once(self, url: str, part: Path, offset: int,
                       expected_size: int) -> tuple[int, int]:
        """请求一次并尽量追加到 .part；返回 (最终总字节数, 文件总大小)。"""
        headers = {"User-Agent": UA}
        if offset > 0:
            headers["Range"] = f"bytes={offset}-"
        req = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(req, timeout=DOWNLOAD_READ_TIMEOUT) as resp:
            status = int(getattr(resp, "status", 200) or 200)
            clen = int(resp.headers.get("Content-Length") or 0)
            total = expected_size
            if status not in (200, 206):
                raise RuntimeError(f"HTTP {status}")
            if status == 206:
                raw_range = str(resp.headers.get("Content-Range") or "").strip()
                m = re.fullmatch(r"bytes\s+(\d+)-(\d+)/(\d+|\*)", raw_range, flags=re.I)
                if not m:
                    raise _RestartDownload("续传响应缺少有效的 Content-Range，改为从头下载")
                start, end = int(m.group(1)), int(m.group(2))
                size_text = m.group(3)
                if start != offset or end < start:
                    raise _RestartDownload("续传响应范围与本地进度不一致，改为从头下载")
                if clen and clen != end - start + 1:
                    raise _RestartDownload("续传响应长度不一致，改为从头下载")
                if size_text != "*":
                    total = int(size_text)
                    if total <= end:
                        raise _RestartDownload("续传响应的文件总大小异常，改为从头下载")
                elif not total:
                    total = offset + clen
                if expected_size and total != expected_size:
                    raise _RestartDownload("续传响应的文件总大小与更新清单不一致，改为从头下载")
            else:
                if offset > 0:
                    self.log("info", "下载服务器不支持断点续传，本次从头下载")
                    offset = 0
                if clen > 0:
                    if expected_size and clen != expected_size:
                        raise _RestartDownload("服务器返回的文件大小与更新清单不一致，改为从头下载")
                    total = clen
                elif expected_size:
                    total = expected_size
            if expected_size and total and total != expected_size:
                raise _RestartDownload("服务器返回的文件总大小与更新清单不一致，改为从头下载")
            with self._lock:
                self._state.update({
                    "resumed_from": offset,
                    "progress": min(99, int(offset * 100 / total)) if total else 0,
                })
            got = offset
            reader = getattr(resp, "read1", resp.read)
            with part.open("ab" if offset else "wb") as fh:
                while True:
                    self._check_cancel()
                    self._wait_until_resumed()
                    # read1 只做一次底层读取，慢网时也能持续落盘/检查取消；
                    # 服务端提前断开时下一轮返回 EOF，再由外层核对实际大小重试。
                    chunk = reader(256 * 1024)
                    if not chunk:
                        break
                    fh.write(chunk)
                    got += len(chunk)
                    if total:
                        with self._lock:
                            self._state["progress"] = min(99, int(got * 100 / total))
            return got, int(total or 0)

    def _download(self, asset: dict[str, Any]) -> Path:
        url = str(asset.get("url") or "")
        if not url:
            raise RuntimeError("更新清单里没有下载地址")
        name = self._safe_download_name(asset)
        root = self._download_root()
        tmp = root / name
        part = tmp.with_suffix(tmp.suffix + ".part")
        meta = Path(str(part) + ".meta.json")
        part.parent.mkdir(parents=True, exist_ok=True)
        expected_size = int(asset.get("size") or 0)
        sha = str(asset.get("sha256") or "").lower()
        identity = {"url": url, "name": name, "size": expected_size, "sha256": sha}
        offset = self._resume_offset(part, meta, identity, expected_size)
        if expected_size and offset == expected_size:
            if not sha or _sha256_file(part) == sha:
                self._finalize_download(tmp, part, meta)
                with self._lock:
                    self._state.update({"progress": 100, "error": "", "retry_wait": 0})
                return tmp
            self._discard_partial(part, meta)
            offset = 0
        with self._lock:
            self._state.update({
                "resumed_from": offset,
                "progress": min(99, int(offset * 100 / expected_size)) if expected_size else 0,
            })
        last_error: Exception | None = None
        for attempt in range(1, DOWNLOAD_MAX_ATTEMPTS + 1):
            self._check_cancel()
            self._wait_until_resumed()
            self._write_partial_meta(meta, identity)
            with self._lock:
                self._state.update({"attempt": attempt, "retry_wait": 0, "error": ""})
            try:
                self._download_once(url, part, offset, expected_size)
                try:
                    actual = part.stat().st_size
                except OSError as exc:
                    raise _RestartDownload(f"下载文件无法读取：{exc}") from exc
                if expected_size and actual != expected_size:
                    if actual < expected_size:
                        raise _IncompleteDownload(f"下载不完整（{actual}/{expected_size} 字节）")
                    raise _RestartDownload("下载文件超出更新清单大小，已丢弃")
                if sha and _sha256_file(part) != sha:
                    raise _RestartDownload("下载文件 SHA256 校验失败，已丢弃并重新下载")
                self._finalize_download(tmp, part, meta)
                with self._lock:
                    self._state.update({
                        "progress": 100, "error": "", "retry_wait": 0, "attempt": attempt,
                    })
                return tmp
            except UpdateCancelled:
                raise
            except Exception as exc:  # noqa: BLE001
                if isinstance(exc, urllib.error.HTTPError):
                    code = exc.code
                    try:
                        exc.close()
                    except Exception:  # noqa: BLE001
                        pass
                    if code == 416:
                        exc = _RestartDownload("服务器拒绝了续传位置，改为从头下载")
                if isinstance(exc, _RestartDownload):
                    self._discard_partial(part, meta)
                    offset = 0
                else:
                    try:
                        offset = part.stat().st_size if part.is_file() else 0
                    except OSError:
                        offset = 0
                    if expected_size and offset > expected_size:
                        self._discard_partial(part, meta)
                        offset = 0
                last_error = exc
                if not _is_transient_download_error(exc):
                    raise
                message = _friendly_error(exc)
                if attempt >= DOWNLOAD_MAX_ATTEMPTS:
                    raise RuntimeError(f"下载失败（已尝试 {attempt} 次）：{message}") from exc
                delay = DOWNLOAD_BACKOFF_SECONDS[min(attempt - 1, len(DOWNLOAD_BACKOFF_SECONDS) - 1)]
                with self._lock:
                    self._state.update({"error": message, "retry_wait": float(delay)})
                try:
                    self.log("warn", f"更新下载中断：{message}（第 {attempt}/{DOWNLOAD_MAX_ATTEMPTS} 次），"
                                     f"{delay:g} 秒后自动重试")
                except Exception:  # noqa: BLE001
                    pass
                self._sleep_before_retry(delay)
        raise RuntimeError(str(last_error or "下载失败"))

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
                self._state.update({"status": "available", "progress": 0, "error": "",
                                    "paused": False, "attempt": 0, "retry_wait": 0,
                                    "resumed_from": 0})
            try:
                self.log("info", "更新下载已停止")
            except Exception:  # noqa: BLE001
                pass
        except Exception as exc:  # noqa: BLE001
            message = _friendly_error(exc)
            with self._lock:
                self._state.update({"status": "error", "error": message, "retry_wait": 0})
            try:
                self.log("warn", f"更新失败：{message}（{exc}）")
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
