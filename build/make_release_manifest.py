# -*- coding: utf-8 -*-
"""生成 GitHub Release 的 ASCII 资产和 update.json。

增量策略：
- 只对最近 3 个版本提供 app-only 增量包；
- 更旧版本、runtime-id 不一致时，程序会自动回退到完整 Setup；
- 增量包不包含 runtime/vendor，所以 runtime-id 必须与 update.json 一致。

示例（发布 v0.2.1，可增量升级自 v0.2.0 / v0.1.8 / v0.1.7）：
  python build/make_release_manifest.py --version 0.2.1 \
    --from 0.2.0,0.1.8,0.1.7 --runtime py313
"""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
from pathlib import Path

SUFFIX = {
    "portable": "便携版.zip",
    "setup": "安装版.exe",
    "app": "程序更新.zip",
}
ASCII = {
    "portable": "Portable.zip",
    "setup": "Setup.exe",
    "app": "Update.zip",
}


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--version", required=True)
    ap.add_argument("--release-dir", required=True)
    ap.add_argument("--asset-dir", default="")
    ap.add_argument("--display-name", default="极巨大冒险助手")
    ap.add_argument("--from", dest="from_versions", default="",
                    help="逗号分隔的可增量旧版本，例如 0.3.13,0.3.12,0.3.11")
    ap.add_argument("--runtime", default="py313")
    ap.add_argument("--repo", default="junlifun/max-lair-helper")
    ap.add_argument("--no-incremental", action="store_true")
    a = ap.parse_args()

    release = Path(a.release_dir).resolve()
    assets = Path(a.asset_dir).resolve() if a.asset_dir else release / "github"
    assets.mkdir(parents=True, exist_ok=True)
    version = a.version.lstrip("v")
    base = f"https://github.com/{a.repo}/releases/download/v{version}"
    out: dict[str, dict] = {}
    for key, suffix in SUFFIX.items():
        src = release / f"{a.display_name}-{version}-{suffix}"
        if not src.is_file():
            raise SystemExit(f"缺少文件：{src}")
        name = f"MaxLairHelper-{version}-{ASCII[key]}"
        dst = assets / name
        shutil.copy2(src, dst)
        out[key] = {"name": name, "size": dst.stat().st_size,
                    "sha256": sha256(dst), "url": f"{base}/{name}"}

    froms = [x.strip().lstrip("v") for x in a.from_versions.split(",") if x.strip()]
    if len(froms) > 20:
        # 发布时可能要用同一份清单覆盖本轮全部测试版 + 上一正式版；客户端只按
        # `from` 列表做成员判断，不依赖旧的 10 项上限。
        raise SystemExit("增量最多支持 20 个旧版本")
    data: dict = {
        "schema": 1,
        "version": version,
        "release_url": f"https://github.com/{a.repo}/releases/tag/v{version}",
        "assets": out,
    }
    notes = Path(__file__).resolve().parents[1] / "docs" / "RELEASE_NOTES.md"
    if notes.is_file():
        data["notes"] = notes.read_text(encoding="utf-8")
    if froms and not a.no_incremental:
        data["incremental"] = {
            "from": froms,
            "runtime": a.runtime,
            "asset": out["app"],
        }
    (assets / "update.json").write_text(json.dumps(data, ensure_ascii=False, indent=2),
                                        encoding="utf-8")
    (assets / "SHA256SUMS.txt").write_text(
        "\n".join(f"{v['sha256']}  {v['name']}" for v in out.values()) + "\n",
        encoding="utf-8")
    print(assets)
    print(json.dumps({"version": version, "from": froms,
                      "incremental": "incremental" in data}, ensure_ascii=False))


if __name__ == "__main__":
    main()
