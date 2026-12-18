# -*- coding: utf-8 -*-
"""生成小程序更新包：只包含程序/前端/资源，不含 runtime 和 vendor。"""
from __future__ import annotations

import argparse
import zipfile
from pathlib import Path

INCLUDE_FILES = ("app.py", "launcher.py", "README.md", "LICENSE", "LICENSES.md", "AGENTS.md",
                 "requirements.txt", "requirements-host.txt",
                 "vendor/pokeldn/bin/swsh_host.py")
INCLUDE_DIRS = ("core", "ui", "resources", "docs")
# 内部工作记录不属于发行内容；即使旧 stage 里残留，也不打进更新包。
EXCLUDE_FILES = {"docs/HANDOFF.md", "docs/WORKLOG.md", "docs/PENDING.md"}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--stage", required=True)
    ap.add_argument("--release", required=True)
    ap.add_argument("--display-name", default="极巨大冒险助手")
    ap.add_argument("--version", required=True)
    a = ap.parse_args()
    stage = Path(a.stage)
    release = Path(a.release)
    release.mkdir(parents=True, exist_ok=True)
    out = release / f"{a.display_name}-{a.version}-程序更新.zip"
    if out.exists():
        out.unlink()
    with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=5) as zf:
        for name in INCLUDE_FILES:
            p = stage / name
            if p.is_file():
                zf.write(p, f"{a.display_name}/{name}")
        for name in INCLUDE_DIRS:
            base = stage / name
            if not base.is_dir():
                continue
            for p in sorted(base.rglob("*")):
                if p.is_file():
                    rel = p.relative_to(stage).as_posix()
                    if rel in EXCLUDE_FILES or "/__pycache__/" in rel or rel.endswith(".pyc"):
                        continue
                    zf.write(p, f"{a.display_name}/{rel}")
    print(out, out.stat().st_size)


if __name__ == "__main__":
    main()
