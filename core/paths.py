# -*- coding: utf-8 -*-
"""唯一路径入口：程序资源、用户数据、缓存、日志分开。

安装版：程序在 Program Files 或 LocalAppData\\Programs，用户数据在 %LOCALAPPDATA%；
便携版：没有 .installed 标记，数据放在程序目录的 data/ 下。

任何业务代码都不应该再手写 "运行"/"资源"/"外部" 这些旧目录名。
"""
from __future__ import annotations

import json
import os
import shutil
import sys
from pathlib import Path

APP_NAME = "MaxLairHelper"
LEGACY_DATA_DIRNAME = "运行"


def app_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def resources_dir() -> Path:
    return app_dir() / "resources"


def labels_dir() -> Path:
    return resources_dir() / "labels"


def vendor_dir() -> Path:
    return app_dir() / "vendor" / "pokeldn"


def is_installed() -> bool:
    return (app_dir() / ".installed").is_file()


def _localappdata() -> Path:
    base = os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA")
    if base:
        return Path(base)
    return Path.home() / "AppData" / "Local"


def data_dir() -> Path:
    override = os.environ.get("MAXLAIR_DATA_DIR", "").strip()
    if override:
        return Path(override).expanduser().resolve()
    if is_installed():
        return _localappdata() / APP_NAME
    return app_dir() / "data"


def ensure_dirs() -> None:
    for path in (data_dir(), logs_dir(), captures_dir(), cache_dir(),
                 data_dir() / "dialog", data_dir() / "webview", keys_dir(),
                 cache_dir() / "sprites"):
        path.mkdir(parents=True, exist_ok=True)


def settings_file() -> Path:
    return data_dir() / "settings.json"


def profiles_file() -> Path:
    return data_dir() / "profiles.json"


def legendaries_file() -> Path:
    return data_dir() / "legendaries.json"


def captures_dir() -> Path:
    return data_dir() / "captures"


def logs_dir() -> Path:
    return data_dir() / "logs"


def boss_judge_dir() -> Path:
    """神兽判定页面截图（独立调试开关；与真实闪光证据 captures/ 分开存）。"""
    return data_dir() / "boss_judge"


def cache_dir() -> Path:
    return data_dir() / "cache"


def sprites_dir() -> Path:
    return cache_dir() / "sprites"


def keys_dir() -> Path:
    return data_dir() / "keys"


def dialog_dir() -> Path:
    return data_dir() / "dialog"


def webview_dir() -> Path:
    return data_dir() / "webview"


def edge_profile_dir() -> Path:
    return data_dir() / ".edge-profile"


def _copy_tree(src: Path, dst: Path) -> None:
    if not src.is_dir():
        return
    dst.mkdir(parents=True, exist_ok=True)
    for item in src.iterdir():
        target = dst / item.name
        try:
            if item.is_dir():
                if not target.exists():
                    shutil.copytree(item, target)
            elif not target.exists():
                shutil.copy2(item, target)
        except OSError:
            continue


def migrate_legacy() -> None:
    """把旧的 运行/ 布局复制到新数据目录；只复制，不删除旧目录。"""
    legacy = app_dir() / LEGACY_DATA_DIRNAME
    if not legacy.is_dir():
        return
    data = data_dir()
    data.mkdir(parents=True, exist_ok=True)
    legacy_data = legacy / "data"
    if legacy_data.is_dir():
        for name in ("settings.json", "profiles.json", "legendaries.json"):
            src = legacy_data / name
            dst = data / name
            if src.is_file() and not dst.exists():
                try:
                    shutil.copy2(src, dst)
                except OSError:
                    pass
        _copy_tree(legacy_data / "dialog", data / "dialog")
        _copy_tree(legacy_data / "webview", data / "webview")
    _copy_tree(legacy / "captures", captures_dir())
    _copy_tree(legacy / "logs", logs_dir())
    _copy_tree(legacy / ".edge-profile", edge_profile_dir())
    legacy_keys = resources_dir() / "keys"
    if legacy_keys.is_dir():
        _copy_tree(legacy_keys, keys_dir())


def init() -> None:
    migrate_legacy()
    ensure_dirs()
    seed = resources_dir() / "legendaries.json"
    if seed.is_file() and not legendaries_file().exists():
        try:
            shutil.copy2(seed, legendaries_file())
        except OSError:
            pass
    # 首次安装带上一份空白默认方案（不含个人路线、统计或已闪标记）。
    # 已存在的真实用户数据绝不覆盖；只有“刚建出来的全空默认方案”才载入种子。
    profile_seed = resources_dir() / "profiles.json"
    if profile_seed.is_file():
        marker = data_dir() / ".profiles_seeded"
        if not profiles_file().exists():
            try:
                shutil.copy2(profile_seed, profiles_file())
                marker.write_text("1", encoding="ascii")
            except OSError:
                pass
        elif not marker.exists() and _profiles_are_blank(profiles_file()):
            try:
                shutil.copy2(profile_seed, profiles_file())
                marker.write_text("1", encoding="ascii")
            except OSError:
                pass


def _profiles_are_blank(path: Path) -> bool:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        rows = data.get("profiles") if isinstance(data, dict) else data
    except (OSError, ValueError):
        return False
    if not isinstance(rows, list) or not rows:
        return True
    for row in rows:
        if not isinstance(row, dict):
            continue
        if str(row.get("seed") or "").strip():
            return False
        st = row.get("stats") or {}
        if int(st.get("runs") or 0) or int(st.get("shinies") or 0):
            return False
        if str(row.get("notes") or "").strip():
            return False
        for node in (row.get("nodes") or []):
            if not isinstance(node, dict):
                continue
            if int(node.get("route") or 1) != 1 or str(node.get("capture") or "skip") != "skip":
                return False
            if int(node.get("encounter") or 0) or int(node.get("ball_right") or 0):
                return False
    return True
