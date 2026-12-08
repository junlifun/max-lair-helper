# -*- coding: utf-8 -*-
"""极巨大冒险助手启动器：双击启动随包 Python，不依赖系统 Python。"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path


def main() -> None:
    base = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parent
    app = base / "app.py"
    runtime = base / "runtime"
    pythonw = runtime / "pythonw.exe"
    if not pythonw.is_file():
        pythonw = base / "pythonw.exe"
    if not pythonw.is_file():
        pythonw = Path(sys.executable)
    creationflags = 0
    if os.name == "nt":
        creationflags = 0x00000008 | 0x00000200  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    subprocess.Popen([str(pythonw), str(app)], cwd=str(base),
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, creationflags=creationflags,
                     close_fds=True)


if __name__ == "__main__":
    main()
