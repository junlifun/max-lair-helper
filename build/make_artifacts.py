# -*- coding: utf-8 -*-
"""生成 portable zip / update.json / SHA256SUMS（构建脚本最后一步）。"""
from __future__ import annotations

import argparse
import hashlib
import json
import zipfile
from pathlib import Path

APP_NAME = "MaxLairHelper"


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def make_zip(stage: Path, out: Path) -> None:
    if out.exists():
        out.unlink()
    with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=5) as zf:
        for path in sorted(stage.rglob("*")):
            if not path.is_file():
                continue
            rel = path.relative_to(stage)
            if rel.parts and rel.parts[0].lower() == "data":
                continue
            zf.write(path, f"{APP_NAME}/{rel.as_posix()}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--version", required=True)
    ap.add_argument("--stage", required=True)
    ap.add_argument("--release", required=True)
    ap.add_argument("--root", required=True)
    ap.add_argument("--owner", default="junlifun")
    ap.add_argument("--repo", default="max-lair-helper")
    a = ap.parse_args()

    root = Path(a.root)
    stage = Path(a.stage)
    release = Path(a.release)
    release.mkdir(parents=True, exist_ok=True)
    required = [
        stage / "app.py",
        stage / "MaxLairHelper.exe",
        stage / "runtime" / "pythonw.exe",
        stage / "runtime" / "Lib" / "site-packages" / "flask" / "__init__.py",
        stage / "resources" / "labels",
    ]
    missing = [str(p) for p in required if not p.exists()]
    if missing:
        raise SystemExit("stage 不完整，拒绝打包：\n" + "\n".join(missing))

    zip_path = release / f"{APP_NAME}-{a.version}-portable.zip"
    make_zip(stage, zip_path)

    setup = release / f"{APP_NAME}-{a.version}-Setup.exe"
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
