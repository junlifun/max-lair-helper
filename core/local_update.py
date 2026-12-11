# -*- coding: utf-8 -*-
"""本地选择 ZIP/EXE 更新包：校验、暂存、退出后安装并重启。"""
from __future__ import annotations

import os
import re
import subprocess
import time
import uuid
import zipfile
from pathlib import Path, PurePosixPath

from . import paths

MAX_BYTES = 450 * 1024 * 1024


def ps_quote(value: str) -> str:
    return "'" + str(value).replace("'", "''") + "'"


def _safe_zip_name(name: str) -> bool:
    p = PurePosixPath(name.replace("\\", "/"))
    return not p.is_absolute() and ".." not in p.parts


class LocalUpdate:
    def __init__(self):
        self.dir = paths.cache_dir() / "updates"
        self.dir.mkdir(parents=True, exist_ok=True)
        self._manual: dict | None = None
        self.on_shutdown = None

    def stage(self, storage) -> dict:
        filename = Path(getattr(storage, "filename", "") or "").name
        suffix = Path(filename).suffix.lower()
        if suffix not in {".zip", ".exe"}:
            return {"ok": False, "error": "只支持 .zip 或 .exe 更新包"}
        token = f"manual-{uuid.uuid4().hex}{suffix}"
        dest = self.dir / token
        try:
            storage.save(dest)
        except OSError as exc:
            return {"ok": False, "error": f"保存更新包失败：{exc}"}
        try:
            if dest.stat().st_size <= 0 or dest.stat().st_size > MAX_BYTES:
                raise ValueError("更新包为空或超过 450 MB")
            if suffix == ".exe":
                with dest.open("rb") as fh:
                    if fh.read(2) != b"MZ":
                        raise ValueError("所选文件不是有效的 Windows 安装程序")
                m = re.search(r"(\d+\.\d+\.\d+(?:-v\d+)?)", filename)
                info = {"kind": "setup", "version": m.group(1) if m else "", "root": "",
                        "message": "已选择安装包，将静默覆盖当前程序并保留用户数据。"}
            else:
                info = self._inspect_zip(dest)
                info["message"] = "ZIP 结构校验通过，将覆盖程序文件并保留用户数据。"
            info.update({"ok": True, "token": token, "name": filename,
                         "size": dest.stat().st_size, "path": str(dest)})
            self._manual = info
            return info
        except Exception as exc:  # noqa: BLE001
            dest.unlink(missing_ok=True)
            return {"ok": False, "error": str(exc)[:300]}

    def _inspect_zip(self, path: Path) -> dict:
        try:
            with zipfile.ZipFile(path) as zf:
                names = [n for n in zf.namelist() if not n.endswith("/")]
                if len(names) > 200000:
                    raise ValueError("更新包文件数量异常")
                for name in names:
                    if not _safe_zip_name(name):
                        raise ValueError("更新包包含不安全路径")
                candidates = [n for n in names
                              if n.replace("\\", "/").endswith("app.py")
                              and n.count("/") <= 2]
                if not candidates:
                    raise ValueError("更新包缺少 app.py，不是本程序更新包")
                app_name = sorted(candidates, key=lambda x: x.count("/"))[0]
                app_path = PurePosixPath(app_name.replace("\\", "/"))
                root = "" if str(app_path.parent) == "." else str(app_path.parent).rstrip("/") + "/"
                existing = {n.replace("\\", "/") for n in names}
                if root + "ui/index.html" not in existing:
                    raise ValueError("更新包缺少 ui/index.html")
                with zf.open(app_name) as fh:
                    text = fh.read(2 * 1024 * 1024).decode("utf-8", errors="replace")
                m = re.search(r"APP_VERSION\s*=\s*['\"]([^'\"]+)['\"]", text)
                return {"kind": "zip", "version": m.group(1) if m else "",
                        "root": root}
        except zipfile.BadZipFile:
            raise ValueError("更新包不是有效的 ZIP，可能下载不完整")

    def install(self) -> dict:
        info = self._manual
        if not info:
            return {"ok": False, "error": "请先选择并校验更新包"}
        package = Path(info["path"])
        if not package.is_file():
            return {"ok": False, "error": "更新包已不存在，请重新选择"}
        app_dir = paths.app_dir()
        app = app_dir / "极巨大冒险助手.exe"
        if not app.is_file():
            app = app_dir / "MaxLairHelper.exe"
        script = Path(os.environ.get("TEMP", str(Path.home()))) / "maxlair_manual_update.ps1"
        lines = [
            "$parentPid = " + str(os.getpid()),
            "while (Get-Process -Id $parentPid -ErrorAction SilentlyContinue) { Start-Sleep -Milliseconds 300 }",
            "$dir = " + ps_quote(str(app_dir)),
        ]
        if info["kind"] == "setup":
            lines += [
                "Start-Process -FilePath " + ps_quote(str(package)) +
                " -ArgumentList '/SILENT','/SUPPRESSMSGBOXES','/NORESTART',('/DIR=' + $dir) -Wait",
            ]
        else:
            # 不能在 PowerShell 单引号里写 %TEMP%；它不会展开，会生成一个
            # 名为 "%TEMP%" 的目录，随后解压/复制失败。
            tmp_name = "maxlair_manual_" + uuid.uuid4().hex[:8]
            root = str(info.get("root") or "")
            lines += [
                "$tmp = Join-Path $env:TEMP " + ps_quote(tmp_name),
                "Expand-Archive -LiteralPath " + ps_quote(str(package)) + " -DestinationPath $tmp -Force",
                "$src = Join-Path $tmp " + ps_quote(root.rstrip("/")) if root else "$src = $tmp",
                "Copy-Item (Join-Path $src '*') $dir -Recurse -Force",
                "Remove-Item -LiteralPath $tmp -Recurse -Force -ErrorAction SilentlyContinue",
            ]
        lines += [
            "$py = Join-Path (Join-Path $dir 'runtime') 'pythonw.exe'",
            "if (Test-Path $py) { Start-Process -FilePath $py -ArgumentList (Join-Path $dir 'app.py') -WorkingDirectory $dir }",
            "Remove-Item -LiteralPath $PSCommandPath -Force -ErrorAction SilentlyContinue",
        ]
        script.write_text("\n".join(lines) + "\n", encoding="utf-8-sig")
        flags = 0
        if os.name == "nt":
            flags = 0x00000008 | 0x00000200
        subprocess.Popen(
            ["cmd.exe", "/c", "start", "", "/min", "powershell.exe",
             "-NoProfile", "-WindowStyle", "Hidden", "-ExecutionPolicy", "Bypass",
             "-File", str(script)],
            close_fds=True, creationflags=flags,
        )
        cb = self.on_shutdown
        if cb is not None:
            try:
                cb("本地更新安装")
            except Exception:
                pass
        time.sleep(3)
        os._exit(0)
