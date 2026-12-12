# -*- coding: utf-8 -*-
"""维护者用的路线库小工具（不随程序运行，不内置 GitHub token）。

用法：
  python tools/route_admin.py list
  python tools/route_admin.py add --input route.json --id zacian-01 --author JunLi
  python tools/route_admin.py delete --id zacian-01
  python tools/route_admin.py push -m "routes: add zacian-01"

route.json 可以是程序导出的方案 JSON，或带 route_id/species/notes 的路线 JSON。
线路按宝可梦分目录：routes/pokemon/<图鉴号>-<名字>/<route_id>.json
index.json 只存轻量元数据；完整方案和备注在单条路线文件里。
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import time
from pathlib import Path

# Windows 控制台默认 GBK；路线名里的「・」等字符会导致打印报错，统一用 UTF-8。
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

ROOT = Path(__file__).resolve().parents[1]
ROUTES = ROOT / "routes"
INDEX = ROUTES / "index.json"


def fail(msg: str) -> "NoReturn":
    print(f"错误：{msg}", file=sys.stderr)
    raise SystemExit(1)


def load_index() -> dict:
    if not INDEX.is_file():
        return {"schema": 2, "updated": "", "routes": []}
    try:
        data = json.loads(INDEX.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:
        fail(f"读取 index.json 失败：{exc}")
    if not isinstance(data, dict):
        fail("index.json 不是对象")
    rows = data.get("routes")
    data["routes"] = [x for x in rows if isinstance(x, dict)] if isinstance(rows, list) else []
    data["schema"] = 2
    return data


def save_index(data: dict) -> None:
    ROUTES.mkdir(parents=True, exist_ok=True)
    data["schema"] = 2
    data["updated"] = time.strftime("%Y-%m-%d")
    data["routes"] = sorted(data["routes"], key=lambda x: (int(x.get("species") or 0), str(x.get("route_id") or "")))
    tmp = INDEX.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(INDEX)


def slug(text: str, fallback: str = "route") -> str:
    s = re.sub(r"[^0-9A-Za-z_-]+", "-", str(text or "")).strip("-").lower()
    return s[:40] or fallback


def find_route(data: dict, route_id: str) -> tuple[int, dict] | tuple[None, None]:
    for i, row in enumerate(data["routes"]):
        if str(row.get("route_id") or "") == route_id:
            return i, row
    return None, None


def cmd_list(args: argparse.Namespace) -> None:
    data = load_index()
    rows = data["routes"]
    if not rows:
        print("路线库为空")
        return
    by: dict[int, list[dict]] = {}
    for row in rows:
        by.setdefault(int(row.get("species") or 0), []).append(row)
    for species in sorted(by):
        print(f"#{species}  {len(by[species])} 条")
        for row in by[species]:
            active = "" if row.get("active", True) else " [已下架]"
            print(f"  {row.get('route_id')}  {row.get('name', '')}  seed={row.get('seed') or '随机'}{active}")
            print(f"    {row.get('file')}")


def sanitize_route(profile: dict, route_id: str) -> dict:
    """去掉只属于本地用户的私人数据，只留下别人开刷需要的配置。"""
    out = json.loads(json.dumps(profile, ensure_ascii=False))
    for key in ("shiny_mark", "stats", "enabled", "updated", "id"):
        out.pop(key, None)
    out["id"] = route_id
    # 旧版右键次数已废弃，不再上传，避免别人误以为还要按次数选球
    for item in [out, out.get("final") or {}] + list(out.get("nodes") or []):
        if isinstance(item, dict):
            item.pop("ball_right", None)
    return out


def cmd_add(args: argparse.Namespace) -> None:
    src = Path(args.input).expanduser()
    if not src.is_file():
        fail(f"输入文件不存在：{src}")
    try:
        raw = json.loads(src.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:
        fail(f"读取输入失败：{exc}")
    if not isinstance(raw, dict):
        fail("路线 JSON 必须是对象")
    profile = raw.get("profile") if isinstance(raw.get("profile"), dict) else raw
    species = int(profile.get("species") or raw.get("species") or 0)
    if species <= 0:
        fail("缺少 species（图鉴号）")
    boss = str(raw.get("boss") or profile.get("name") or raw.get("name") or "").strip()
    name = str(args.name or raw.get("name") or boss or f"路线 {species}").strip()
    route_id = str(args.id or raw.get("route_id") or f"sp{species}-{slug(boss, 'route')}").strip()
    if not re.fullmatch(r"[0-9A-Za-z_.-]{1,80}", route_id):
        fail("route_id 只能包含字母、数字、下划线、点和短横线")
    data = load_index()
    old_i, old = find_route(data, route_id)
    if old is not None and not args.replace:
        fail(f"路线 {route_id} 已存在；要替换请加 --replace")
    version = int(raw.get("version") or (int(old.get("version") or 0) + 1 if old else 1))
    author = str(args.author or raw.get("author") or "").strip()
    notes = str(args.notes if args.notes is not None else (raw.get("notes") or profile.get("notes") or "")).strip()

    safe_boss = re.sub(r'[\\/:*?"<>|]+', "_", str(boss or "")).strip()[:30] or "pokemon"
    folder = ROUTES / "pokemon" / f"{species:04d}-{safe_boss}"
    folder.mkdir(parents=True, exist_ok=True)
    out = sanitize_route(profile, route_id)
    out.update({
        "route_id": route_id,
        "species": species,
        "name": name,
        "boss": boss,
        "seed": str(profile.get("seed") or raw.get("seed") or "").strip(),
        "notes": notes,
        "author": author,
        "version": version,
        "updated": time.strftime("%Y-%m-%d"),
        "active": True,
    })
    target = folder / f"{route_id}.json"
    target.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    rel = target.relative_to(ROUTES).as_posix()
    meta = {
        "route_id": route_id,
        "species": species,
        "name": name,
        "boss": boss,
        "seed": out["seed"],
        "author": author,
        "version": version,
        "updated": out["updated"],
        "active": True,
        "notes": notes,
        "file": rel,
    }
    if old_i is not None:
        data["routes"][old_i] = meta
    else:
        data["routes"].append(meta)
    save_index(data)
    print(f"已写入 {target.relative_to(ROOT)}")
    print("已清除私人数据：已刷次数、闪光统计、手动闪光标记、私人更新时间和旧版 ball_right")
    print(f"索引：{rel}  {route_id}  v{version}")


def cmd_delete(args: argparse.Namespace) -> None:
    data = load_index()
    i, row = find_route(data, args.id)
    if row is None:
        fail(f"找不到路线：{args.id}")
    if args.archive:
        row["active"] = False
        row["updated"] = time.strftime("%Y-%m-%d")
        save_index(data)
        print(f"已下架 {args.id}（文件保留）")
        return
    path = ROUTES / str(row.get("file") or "")
    data["routes"].pop(i)
    save_index(data)
    if path.is_file():
        path.unlink()
    print(f"已删除 {args.id} 及其文件")


def cmd_clean(args: argparse.Namespace) -> None:
    """清洗 routes/pokemon 下已经写入的路线文件。"""
    count = 0
    for path in sorted((ROUTES / "pokemon").rglob("*.json")):
        try:
            raw = json.loads(path.read_text(encoding="utf-8-sig"))
            if not isinstance(raw, dict):
                continue
            rid = str(raw.get("route_id") or path.stem)
            clean = sanitize_route(raw, rid)
            for key in ("route_id", "species", "name", "boss", "seed", "notes",
                        "author", "version", "updated", "active"):
                if key in raw:
                    clean[key] = raw[key]
            path.write_text(json.dumps(clean, ensure_ascii=False, indent=2), encoding="utf-8")
            count += 1
            print(f"已清洗 {path.relative_to(ROOT)}")
        except (OSError, ValueError) as exc:
            print(f"跳过 {path}: {exc}", file=sys.stderr)
    print(f"完成：清洗 {count} 条路线")


def cmd_push(args: argparse.Namespace) -> None:
    subprocess.run(["git", "add", "routes"], cwd=ROOT, check=True)
    if subprocess.run(["git", "diff", "--cached", "--quiet"], cwd=ROOT).returncode != 0:
        subprocess.run(["git", "commit", "-m", args.message], cwd=ROOT, check=True)
    subprocess.run(["git", "push", "origin", "main"], cwd=ROOT, check=True)
    print("已推送 routes/")


def main() -> None:
    ap = argparse.ArgumentParser(description="路线库维护工具")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("list", help="列出路线")
    p.set_defaults(func=cmd_list)
    p = sub.add_parser("add", help="新增/替换路线")
    p.add_argument("--input", required=True, help="导出方案或路线 JSON")
    p.add_argument("--id", help="稳定 route_id；不填自动生成")
    p.add_argument("--name", help="路线显示名")
    p.add_argument("--author", default="JunLi", help="作者（默认 JunLi）")
    p.add_argument("--notes", help="备注（覆盖输入文件里的 notes）")
    p.add_argument("--replace", action="store_true", help="route_id 已存在时替换")
    p.set_defaults(func=cmd_add)
    p = sub.add_parser("delete", help="删除或下架路线")
    p.add_argument("--id", required=True)
    p.add_argument("--archive", action="store_true", help="只标记下架，不删除文件")
    p.set_defaults(func=cmd_delete)
    p = sub.add_parser("clean", help="清洗已有路线里的私人统计和标记")
    p.set_defaults(func=cmd_clean)
    p = sub.add_parser("push", help="git add/commit/push routes")
    p.add_argument("-m", "--message", default="Update route library")
    p.set_defaults(func=cmd_push)
    args = ap.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
