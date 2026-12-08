# -*- coding: utf-8 -*-
"""按命令行的关键字找/杀 python 子进程。

原来这件事是走 PowerShell 的，一次要 1.6 秒，启动阶段被它拖慢；
psutil 扫一遍系统进程只要 20 多毫秒，快两个数量级。
没装 psutil 时再退回 PowerShell。
"""
from __future__ import annotations

import os


def kill_python(keyword: str) -> int:
    """杀掉命令行里含 keyword 的 python.exe / pythonw.exe（不会杀自己）。返回杀掉的个数。"""
    killed = 0
    me = os.getpid()
    try:
        import psutil
    except ImportError:
        psutil = None

    if psutil is not None:
        for proc in psutil.process_iter(["pid", "name", "cmdline"]):
            try:
                if proc.info["pid"] == me:
                    continue
                if (proc.info["name"] or "").lower() not in ("python.exe", "pythonw.exe"):
                    continue
                cmdline = " ".join(proc.info["cmdline"] or [])
                if keyword in cmdline:
                    proc.kill()
                    killed += 1
            except Exception:  # noqa: BLE001 - 进程可能刚好退出
                continue
        return killed

    # 兜底：没有 psutil 时用 PowerShell（慢，但能用）
    import subprocess

    cmd = ("Get-CimInstance Win32_Process | Where-Object { "
           "($_.Name -eq 'python.exe' -or $_.Name -eq 'pythonw.exe') -and "
           f"$_.CommandLine -like '*{keyword}*' }} | "
           "ForEach-Object { Stop-Process -Id $_.ProcessId -Force }")
    try:
        subprocess.run(["powershell", "-NoProfile", "-Command", cmd],
                       capture_output=True, timeout=10,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except Exception:  # noqa: BLE001
        pass
    return 0
