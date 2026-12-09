# -*- coding: utf-8 -*-
"""生成便携包、更新清单和校验值。

本地构建用 --fixed --no-manifest，文件名固定、只保留最新；
以后发布 GitHub 时用版本化文件名并生成 update.json。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import zipfile
from pathlib import Path


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def make_zip(stage: Path, out: Path, root_name: str) -> None:
    if out.exists():
        out.unlink()
    with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=5) as zf:
        for path in sorted(stage.rglob("*")):
            if not path.is_file():
                continue
            rel = path.relative_to(stage)
            if rel.parts and rel.parts[0].lower() == "data":
                continue
            zf.write(path, f"{root_name}/{rel.as_posix()}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--version", required=True)
    ap.add_argument("--stage", required=True)
    ap.add_argument("--release", required=True)
    ap.add_argument("--root", required=True)
    ap.add_argument("--display-name", default="极巨大冒险助手")
    ap.add_argument("--owner", default="junlifun")
    ap.add_argument("--repo", default="max-lair-helper")
    ap.add_argument("--fixed", action="store_true")
    ap.add_argument("--no-manifest", action="store_true")
    a = ap.parse_args()

    root = Path(a.root)
    stage = Path(a.stage)
    release = Path(a.release)
    release.mkdir(parents=True, exist_ok=True)

    required = [
        stage / "app.py",
        stage / f"{a.display_name}.exe",
        stage / "runtime" / "pythonw.exe",
        stage / "runtime" / "Lib" / "site-packages" / "flask" / "__init__.py",
        stage / "resources" / "labels",
    ]
    missing = [str(p) for p in required if not p.exists()]
    if missing:
        raise SystemExit("stage 不完整，拒绝打包：\n" + "\n".join(missing))

    if a.fixed:
        zip_path = release / f"{a.display_name}-{a.version}-便携版.zip"
    else:
        zip_path = release / f"{a.display_name}-{a.version}-portable.zip"
    make_zip(stage, zip_path, a.display_name)

    if a.fixed:
        setup = release / f"{a.display_name}-{a.version}-安装版.exe"
    else:
        setup = release / f"{a.display_name}-{a.version}-Setup.exe"

    base = f"https://github.com/{a.owner}/{a.repo}/releases/download/v{a.version}"
    assets = {}
    for key, path in (("portable", zip_path), ("setup", setup)):
        if path.is_file():
            assets[key] = {
                "name": path.name,
                "size": path.stat().st_size,
                "sha256": sha256(path),
                "url": f"{base}/{path.name}",
            }

    if not a.no_manifest:
        notes_path = root / "docs" / "RELEASE_NOTES.md"
        notes = notes_path.read_text(encoding="utf-8") if notes_path.is_file() else ""
        update = {
            "schema": 1,
            "version": a.version,
            "release_url": f"https://github.com/{a.owner}/{a.repo}/releases/tag/v{a.version}",
            "notes": notes,
            "assets": assets,
        }
        (release / "update.json").write_text(json.dumps(update, ensure_ascii=False, indent=2), encoding="utf-8")

    sums = "\n".join(f"{v['sha256']}  {v['name']}" for v in assets.values()) + "\n"
    (release / "SHA256SUMS.txt").write_text(sums, encoding="utf-8")
    print(json.dumps({k: {"size": v["size"], "sha256": v["sha256"][:12]} for k, v in assets.items()},
                     ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
