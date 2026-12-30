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
        "enabled": False,         # 底部对话采集（默认关闭；设置里可开）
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
        "use_lan": False,        # 默认板子（ESP32）模式：板子自己当宿主，不依赖家里 Wi-Fi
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
    return _merge(DEFAULTS, data if isinstance(data, dict) else {})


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
    for cand in cands:
        if cand.is_file():
            return str(cand)
    return sys.executable
