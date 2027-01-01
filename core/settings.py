# -*- coding: utf-8 -*-
"""全局设置：采集卡、手柄服务、pokeldn 路径、开房参数、状态机节奏。"""
from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

from . import paths

ROOT = paths.app_dir()
SETTINGS_FILE = paths.settings_file()

DEFAULTS: dict[str, Any] = {
    "capture": {"index": 0, "width": 1920, "height": 1080, "fps": 12, "backend": "auto",
                "source": "device", "window": "OBS", "device_name": "HCL-UC300L",
                "mode": "virtualcam"},   # virtualcam=OBS 虚拟摄像头（默认） / card=采集卡 / custom
    "pad": {
        "host": "127.0.0.1",
        "port": 47800,
        "serial_port": "",
        "autostart": True,          # 启动时由工具自己拉起 pokeldn.pad.service
    },
    "dialog": {
        # 旧版只有 enabled（截图+日志一起开）。新版拆为两个独立开关；enabled 保留为
        # 兼容字段（= screenshot or log）。读取旧文件时会在 load() 里自动迁移。
        "enabled": False,
        "screenshot": False,     # 保存底部对话截图（jpg）
        "log": False,            # 写 dialog.jsonl 对话记录
    },
    "debug": {
        # 每次到达神兽判定详情页存一张整页截图，供人工复盘；默认关闭，不影响闪光判定。
        "boss_judge_shot": False,
    },
    "pokeldn": {
        "repo": "vendor/pokeldn",
        "python": "",
    },
    "host": {
        "use_lan": False,        # 默认板子开房：板子自己当宿主，不依赖家里 Wi-Fi
        # radio 为空时用 esp32:auto（扫全部串口）。填 COM5 这种就固定那块板子：
        # auto 每次都要逐个试串口，板子被别的程序占着时会连错或连不上。
        "radio": "",
        "baud": 921600,          # pokeldn 上游默认值，低于这个握手会慢
        "data_dir": "",          # 留空 = 用 pokeldn 自己的数据目录
        "keys": "",
        "player_name": "POKELDN",
        "auto_start": True,      # 开始刷的时候自动开房，到匹配界面直接连
        "leave_seconds": 5.0,
        "extra_args": "",
    },
    "engine": {
        "tick_ms": 120,
        "timeouts": {
            "start_screen": 90,
            "battle_entry": 45,
            "battle_turn": 30,
            "result": 60,
            "reload": 30,
        },
    },
    # 一趟冒险的起止约定：
    #   起点 = 研究员面前（或上一趟结算画面），识图推进到「匹配界面」
    #   终点 = 结算完按带走/不带走，下一趟开头的 _stage_enter_lair 再接回研究员的对话
    # 进洞这一段不写死键序：对话长短、目标列表条目数、要不要存档都随账号变化，
    # 只认「目标列表」和「存档询问」两个画面。目标列表里光标默认在最上面，
    # 按一次 ↑ 就绕到最后的「不指定」，所以没有「按几次」这种配置了。
    "flow": {
        "shiny_check": True,       # 结算前逐只查看能力判断闪光
        "speed": "normal",         # ns2 / normal / ns1：按键后的等待倍数
        "auto_recover": True,      # 卡死时自动重启游戏
        "boss_shiny_exit": True,   # 神兽闪光 → 直接退出程序（最高优先）；配置键保持兼容
        "load_guard": True,        # 过载 / 卡死保护（先暂停，持续过载再停止）
        "guard_level": "normal",   # strict / normal / loose
        "auto_restart": False,     # 保护停止 / 连续运行太久时自动重启程序
        "auto_restart_hours": 4,   # 连续运行多少小时后允许自动重启
        # 进洞最多等多久（秒）。真机上从结算到匹配界面一般 30~60 秒。
        "lair_timeout": 180,
    },
    "notify": {
        "enabled": False,          # 出闪/检查未完成时发通知
        "type": "email",           # email / webhook
        "on_boss_shiny": True,     # 神兽闪光
        "on_normal_shiny": True,   # 普通闪光
        "on_incomplete": True,     # 闪光检查没跑完（可能漏看神兽）
        "on_stopped_unrecovered": True,  # 异常停机且没有重开游戏继续时的兜底提醒
        "email": {
            "smtp": "smtp.qq.com",
            "port": 465,
            "user": "",            # 发件 QQ 邮箱
            "auth_code": "",       # QQ 邮箱 SMTP 授权码（不是登录密码）
            "to": "",              # 收件邮箱；留空 = 发给自己
        },
        "webhook": {"url": ""},
    },
    "ocr": {
        "enabled": True,
        "min_score": 0.35,
        # 关键词相似度门槛。0.74 允许错一个字；确认帧数 2 = 连续两帧命中才算，
        # 单帧阈值可以更低而不增加误判（页面切换动画会造出只有一帧的假命中）。
        "tolerance": 0.72,
        "confirm_frames": 2,
        # 自动化操作的玩家昵称（不是板子那个开房角色）。用来认「<昵称>选择中」判断轮次。
        # 换号时改这里。板子角色（开房用）固定第一个选，不归本程序操作。
        "my_name": "",
    },
}


def _merge(base: dict, patch: dict) -> dict:
    out = copy.deepcopy(base)
    for key, value in (patch or {}).items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _merge(out[key], value)
        else:
            out[key] = value
    return out


def load() -> dict[str, Any]:
    if not SETTINGS_FILE.exists():
        return copy.deepcopy(DEFAULTS)
    try:
        data = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return copy.deepcopy(DEFAULTS)
    raw = data if isinstance(data, dict) else {}
    # 旧设置只有 dialog.enabled（true = 截图+日志一起开）。新增两个开关后，第一次读取
    # 要在内存中把旧布尔值迁移成两个独立值，避免升级后用户原有对话采集突然全关。
    dlg = raw.get("dialog")
    if (isinstance(dlg, dict) and "screenshot" not in dlg and "log" not in dlg
            and "enabled" in dlg):
        raw = copy.deepcopy(raw)
        legacy = bool(dlg.get("enabled"))
        raw["dialog"] = {**dlg, "screenshot": legacy, "log": legacy}
    return _merge(DEFAULTS, raw)


def save(patch: dict[str, Any]) -> dict[str, Any]:
    data = _merge(load(), patch)
    SETTINGS_FILE.parent.mkdir(parents=True, exist_ok=True)
    SETTINGS_FILE.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return data


def repo_path(settings: dict[str, Any] | None = None) -> Path:
    settings = settings or load()
    raw = str(settings.get("pokeldn", {}).get("repo") or "vendor/pokeldn")
    # 兼容旧设置里的中文目录
    raw = raw.replace("外部/vendor/", "vendor/").replace("外部\\vendor\\", "vendor\\")
    path = Path(raw)
    return path if path.is_absolute() else (paths.app_dir() / path)


_BLEAK_CACHE: dict[str, bool] = {}


def has_bleak(exe: str) -> bool:
    """解释器能否 import bleak（手柄服务依赖）。带缓存，单次探测超时 8 秒。"""
    import subprocess

    if exe in _BLEAK_CACHE:
        return _BLEAK_CACHE[exe]
    ok = False
    try:
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        r = subprocess.run(
            [exe, "-c", "import importlib.util as u,sys; sys.exit(0 if u.find_spec('bleak') else 1)"],
            capture_output=True, timeout=8, creationflags=flags,
        )
        ok = r.returncode == 0
    except Exception:  # noqa: BLE001 - 探测失败按“没有”处理
        ok = False
    _BLEAK_CACHE[exe] = ok
    return ok


def python_exe(settings: dict[str, Any] | None = None) -> str:
    import sys

    settings = settings or load()
    raw = str(settings.get("pokeldn", {}).get("python") or "").strip()
    if raw:
        return raw
    # 发布包：runtime/python.exe；开发环境：当前解释器；最后才找旧 .venv
    cands = [
        paths.app_dir() / "runtime" / "python.exe",
        Path(sys.executable),
        paths.app_dir() / ".venv" / "Scripts" / "python.exe",
    ]
    first_ok = ""
    for cand in cands:
        if cand.is_file():
            if not first_ok:
                first_ok = str(cand)
            # 手柄服务需要 bleak：优先选带 bleak 的解释器，避免拉起后 "No module named 'bleak'"
            if has_bleak(str(cand)):
                return str(cand)
    return first_ok or sys.executable
