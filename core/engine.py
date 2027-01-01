# -*- coding: utf-8 -*-
"""一趟极巨大冒险的状态机。

写成脚本式线程：每个阶段用“等标签 → 按键”的顺序推进，节奏参考 v2.7 脚本，
但所有判断改为识图结果驱动，而不是固定 sleep。
"""
from __future__ import annotations

import json
import os
import random
import re
import threading
import time
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any, Callable

import numpy as np

from . import paths
from . import settings as settings_mod
from . import timing as timing_mod
from . import lan_ui
from .ocr import ITEM_SLOTS, LAIR_BOX, MOVE_ATTR_SLOTS, ROI, OcrReader, roi_label

FLOW_KEYS = ("现在就出发", "选路", "战斗开始", "保存")
BALL_NAMES = ("精灵球", "超级球", "高级球", "大师球", "狩猎球", "等级球", "月亮球", "诱饵球",
              "沉重球", "甜蜜球", "友友球", "梦境球", "速度球", "纪念球", "究极球", "豪华球",
              "治愈球", "巢穴球", "重复球", "计时球", "先机球", "黑暗球", "潜水球", "捕网球",
              "快速球", "竞赛球", "贵重球", "公园球")
# 球列表一圈最多有 BALL_NAMES 这么多种。留足余量：个别球名读空时继续往前扫，
# 不能因为一个位置 OCR 失败就停下；只有整圈都读不到任何球名才安全停止。
BALL_SCAN_MAX = 64
BATTLE_KEYS = ("战斗", "战斗开始", "捕捉", "是否捕捉", "替换", "助威", "极巨准备", "使出")
RESULT_KEYS = ("捉到", "冒险失败", "失去了踪影", "闪光")

# 选租借页的等待节奏（秒）
RENTAL_PAGE_TIMEOUT = 30.0     # 等「按顺序选择」出现
RENTAL_TURN_TIMEOUT = 10.0     # 等轮到自己
RENTAL_TURN_GUESS = 2.5        # 读不到横幅时，队长位置等这么久就直接选
RENTAL_DONE_TIMEOUT = 75.0     # 等真人 + 两个 NPC 选完

# 事件策略的日志用词：NPC 是随机遇到的，"无"表示没预设，遇到时按安全默认处理
RESEARCHER_TEXT = {"none": "无（遇到就不换）", "keep": "不换", "swap": "换"}
BAG_TEXT = {"none": "无（遇到就空手）", "skip": "空手", "pick": "按清单挑"}


_DLG_DROP = set(" \t\r\n，。！？、；：,.!?;:…—～\"'（）()【】[]<>《》·")

# 2026-12-05 用户要求：把本次全部改动 + 尚未实现的待办逐条写进日志，便于直接转发给别人看。
# 启动时逐行 log("info", ...)，日志文件里搜 "ENGINE v20261205d" 就能看到整份清单。
_CHANGELOG_V20261205D = (
    "========== ENGINE v20261205d · 本次改动清单（完整版） ==========",
    "【0】版本：v20261205c → v20261205d。请务必完全关掉旧进程再启动，否则跑的还是旧代码。",
    "【1】结算退出三屏 OCR 判定（新增）：A 确认「不带回」后依次认 17-10 过场气泡 / "
    "17-11「获得了报酬」页 / 17-13 洞口「写下了记录」；任一命中即判退出成功，不再按键。",
    "【2】A 之后只等画面、绝不补 B：等待从 2.5 秒延长到 12 秒；只有「确定吗」确认框"
    "重新出现（说明 A 没生效）才 B 取消重试一次，其余情况存图停下，避免滚乱列表/误开菜单。",
    "【3】收尾阶段（_stage_restart）识别报酬页并按 A「下一步」（最多 3 次），"
    "识别洞口记录对话后安静等下一轮，不再空等 25 秒超时。",
    "【4】新增 OCR ROI：reward_title / reward_next / door_record，并补中文日志名。",
    "【5】实测核对：失败帧 leave_fail_084056.jpg 能读出「之前租用的宝可梦」「都交给了研究员」；"
    "帧差异 23.956 > 缓存阈值 6.0，排除帧缓存问题。四张参考图判据全部命中。",
    "【6】【仍未实现·待办】结尾继续按 A：17-13 洞口写完记录后，"
    "目前引擎只等「辛苦了」再按 A 回洞口；用户指出还需要在结尾继续按 A 推进到"
    "「现在就出发 / 下一轮」，这一项本次仍未修改，原样记录在此，供检查。",
    "================================================================",
)


# 2026-12-05e：按用户反馈补上「结尾继续按 A 推进到洞口」。
_CHANGELOG_V20261205E = (
    "========== ENGINE v20261205e · 本次改动清单 ==========",
    "【0】版本：v20261205d → v20261205e。请完全关掉旧进程再启动（搜日志里的 v20261205e 确认）。",
    "【1】收尾阶段改为自动推进：报酬页 → 按 A（下一步）；洞口记录 /「辛苦了」/ 普通对话 → 按 A；"
    "直到看到「现在就出发」才交给进洞阶段。",
    "【2】同一画面按 5 次 A 仍没推动 → 停下并存图 restart_fail_*.jpg，绝不在未知页面继续乱按。",
    "【3】收尾失败不再交给下一轮：_stage_settle 里 _stage_restart 返回 False 会直接停止，"
    "避免新一趟在报酬页/记录页上盲按 A（这就是“结尾收不干净”的原因）。",
    "【4】「不做反应」（timeout=0）保持原来的只等不按，由玩家自己按到洞口。",
    "================================================================",
)


def _dlg_norm(text: str) -> str:
    """比较用：去掉标点和空白，只留文字。"""
    return "".join(ch for ch in str(text) if ch not in _DLG_DROP)


def dialog_frame(band) -> tuple[str, tuple[int, int, int, int]] | tuple[None, None]:
    """判断这条底部带子里有没有「对话框」，并返回 (样式, 框体)。

    只认两种：白底圆角框（亮、中性色）和黑底梯形条（灰 ~#333、中性色）。
    队伍面板/招式面板/纯黑画面/战斗背景都会被排除：
      · 非中性色（粉、棕、青）直接不算
      · 被上下边缘裁掉的（不是完整框）不算
      · 太窄/太矮/太方的（卡片、血条）不算
    """
    import cv2
    h, w = band.shape[:2]
    b = band[:, :, 0].astype(np.int16)
    g = band[:, :, 1].astype(np.int16)
    r = band[:, :, 2].astype(np.int16)
    gray = (b + g + r) / 3.0
    neutral = (np.maximum(np.maximum(b, g), r) - np.minimum(np.minimum(b, g), r)) < 14
    cands = []
    for kind, mask in (("white", neutral & (gray >= 224)),
                       ("dark", neutral & (gray >= 38) & (gray <= 72))):
        m = mask.astype(np.uint8)
        n, _lab, stats, _ = cv2.connectedComponentsWithStats(m, 8)
        for i in range(1, n):
            x, y, bw, bh, area = stats[i]
            if bw < w * 0.35 or bh < 55:
                continue
            if bw < bh * 2.0:
                continue
            # 白框必须是完整的一框（队伍面板会被上边裁掉）；
            # 黑条允许贴着上边（有的系统提示就在最上面），但不能上下都贴（那是黑屏）
            if kind == "white":
                if y <= 2 or y + bh >= h - 2:
                    continue
            elif y <= 2 and y + bh >= h - 2:
                continue
            fill = area / float(bw * bh)
            if fill < 0.5:
                continue
            cands.append((area, kind, (int(x), int(y), int(bw), int(bh))))
    if not cands:
        return None, None
    _, kind, box = max(cands)
    return kind, box


class StopRequested(Exception):
    pass


# 开房没有建立时最多尝试两次：第一次失败后自动清掉旧进程、重新开房；仍失败就安全停止。
# 只约束“开房/匹配”这一小段，不放宽神兽闪光、未闪不带走等安全铁律。
OPEN_ROOM_MAX_ATTEMPTS = 2

# 游戏被恢复流程重启后，Switch 的本地模式会被游戏重置。若程序已经重新走到
# 「正在等待连接」，而本机开房进程仍一条局域网广播都没收到，再等 180 秒只会
# 让 Switch 报「因无人参加，活动已中止」。等 25 秒确认不是正常慢启动后直接
# 安全停下，提示用户重新按 L + R + 左摇杆。只影响本地局域网开房，不碰板子开房，
# 也不会自动导航 Switch 菜单或自动发送组合键。
LAN_REENABLE_STOP_S = 25.0

# 21 系列：游戏重启/调试时用视觉完成“X → 设置 → L+R+左摇杆 → 白框成功 → 回初始”。
# 只从 21-1 无对话框基准进入；每一步都先识别再按键，绝不移动其他菜单项。
LAN_INITIAL_TEMPLATE = "初始画面21"
LAN_OPTION_TEMPLATE = "选项标题21"
LAN_SUCCESS_TEMPLATE = "成功白框21"
LAN_MENU_TIMEOUT = 6.0
LAN_MENU_MOVE_TIMEOUT = 3.0
LAN_OPTION_TIMEOUT = 8.0
LAN_TOGGLE_FEEDBACK_TIMEOUT = 12.0
LAN_PROGRESS_TIMEOUT = 35.0
LAN_RETURN_TIMEOUT = 8.0

# 采集断帧：普通循环超过 3 秒没有新帧就进入等待；按键前按采集模块的 1.2 秒新鲜度再确认。
# 等待期间不识别、不按键、不自动停，采集恢复后自动继续。
CAPTURE_STALE_WAIT = 3.0
CAPTURE_PRESS_FRESH = 1.2
CAPTURE_RECOVERY_POLL_S = 0.25


class Engine:
    def __init__(self, capture, templates, pad, on_log: Callable[[str, str, dict], None] | None = None,
                 on_stat: Callable[[str, dict], None] | None = None,
                 on_host: Callable[[], None] | None = None,
                 on_timing: Callable[[dict, list], None] | None = None):
        self.capture = capture
        self.templates = templates
        self.pad = pad
        self.on_log = on_log
        # on_host()：让 app 层确认"开房程序在跑"，每趟开始和进匹配界面前各叫一次
        self.on_host = on_host
        # on_stat("win"|"fail"|"recover"|"shiny"|"shiny_boss", profile)：预设累计账本
        self.on_stat = on_stat
        self.on_timing = on_timing

        conf = settings_mod.load().get("ocr", {}) or {}
        self.ocr = OcrReader(
            min_score=float(conf.get("min_score") or 0.35),
            enabled=bool(conf.get("enabled", True)),
            tolerance=float(conf.get("tolerance") or 0.74),
        )
        self.my_name = str(conf.get("my_name") or "").strip()
        # 连续帧确认：页面切换有动画，单帧可能同时像两个页面，连续两帧才动手
        self._confirm_frames = max(1, int(conf.get("confirm_frames") or 1))
        # 每块 ROI 最后一次识别的原始结果，超时/兜底时用来交代「到底看到了什么」
        self._last_see: dict[str, dict[str, Any]] = {}
        # OCR 结果缓存：画面没变就不重复跑（这台机器一次 OCR 0.6 秒，一輪 4 次就 2.4 秒）
        self._ocr_key: tuple | None = None
        self._ocr_val = ""
        self._frame_tok = 0
        self._frame_cache = None
        self._frame_cache_at = 0.0
        # 版本标记：改引擎后忘了重启是最常见的"改了没生效"。
        # 启动后搜引擎日志里有没有这一行，没有就说明跑的还是旧进程。
        # 2026-12-05：按用户要求，把本次全部改动 + 未做的待办逐条写进日志，便于直接转发。
        # 启动只打一行版本摘要；完整改动清单保留在源码常量里，不再每次启动逐行写进日志
        self.log("info", "========== ENGINE v20261205e 已启动（改动清单见源码 _CHANGELOG_V20261205*） ==========")
        # 底部对话采集（后台线程）：只看画面变化，静止且主循环空闲时才 OCR
        self.latest_dialog: dict[str, Any] = {}
        self._dlg_thread: threading.Thread | None = None
        self._dlg_stop = threading.Event()
        self._last_activity = 0.0
        # 按键后的等待倍数：NS1 加载慢一点、NS2 快一点（设置里可切换）
        self._speed = 1.0
        # 出错时自动重启游戏（开关在设置/主页/小窗，随时可切）
        self._auto_recover = False
        # 仅用户主动「立即停止/结束停止/退出程序」置真；异常停机邮件不打扰主动停止。
        self._user_stop_requested = False
        self.recoveries = 0
        # 安全停下（闪光/神兽）：绝不允许自动重启游戏来“恢复”
        self._safety_stop = False
        # 神兽闪光后的回调（由主程序注册：直接退出程序）
        self.on_boss_shiny = None
        self.on_notify = None
        # 神兽闪时是否直接退出程序（设置里的开关，默认开；关=只停止不退出）
        self._boss_exit = True
        self._boss_shiny_hit = False
        self._guard_stop = False
        self._take_fail = False
        self._settle_cursor_retry = False
        self._shiny_check_clear = False
        # 开房故障单独计数：普通战斗失败仍按方案的重试规则走；开房连续失败最多自动重开一次。
        self._room_failed = False
        self._room_fail_streak = 0
        # 本轮运行中是否由恢复流程重启过游戏。只用于 Lan 等不到广播时提前停手，
        # 进入过房间后清除，避免后续被误判成“刚重启”。
        self._game_restarted = False
        # 采集断帧时引擎保持运行并原地等待；逻辑时钟冻结，恢复后接着走，不因超时自动停。
        self._capture_waiting = False
        self._capture_wait_total = 0.0
        self._capture_wait_active_total = 0.0
        self.step_started = 0.0
        self._step_started_active = 0.0
        self.progress = 0.0
        self._progress_at = 0.0
        self._tracked_step = None
        self._tracked_at = 0.0
        self._prog_group_cache = None
        # 计时学习：只影响 UI 进度，不参与识别/按键决策。
        self._timing_started = False
        self._timing_finished = False
        self._timing_failed = False
        self._timing_outcome = ""
        self._timing_seed = ""
        self._timing_cfg = ""
        self._timing_started_at = 0.0
        self._timing_last_at = 0.0
        self._timing_ops: list[dict[str, str]] = []
        self._timing_times: list[float] = []
        self._timing_plan: dict[str, Any] | None = None
        self._timing_stats: dict[str, Any] | None = None
        self._timing_plan_idx = 0
        self._timing_turn = 0
        self._timing_finished_at = 0.0
        self._timing_mismatch = False
        self._timing_resume = False
        # 暂停不计入计时：用 active clock，而不是 _now()。
        self._pause_started = 0.0
        self._paused_total = 0.0
        dlg_cfg = settings_mod.load().get("dialog") or {}
        _dlg_legacy = bool(dlg_cfg.get("enabled", False))
        self._dlg_screenshot = bool(dlg_cfg.get("screenshot", _dlg_legacy))
        self._dlg_log = bool(dlg_cfg.get("log", _dlg_legacy))
        self._dlg_enabled = bool(self._dlg_screenshot or self._dlg_log)
        # 调试复盘：每次到达神兽判定详情页保存一张整页图（默认关；只写文件，不参与判定/按键）。
        self._boss_judge_shot = bool((settings_mod.load().get("debug") or {}).get("boss_judge_shot", False))
        # 本趟捕获到的宝可梦（按顺序，最后一个是神兽）：结算时用来数「有几只可以检查」
        self._trip_catches: list[dict[str, Any]] = []
        self.boss_shinies = 0
        self._dlg_last_norm = ""
        self._dlg_last_t = 0.0
        self._dlg_seq = 0
        self._last_small = None

        self._lock = threading.RLock()
        self._thread: threading.Thread | None = None
        self._alive = threading.Event()
        self._paused = threading.Event()
        self._finish_requested = False
        self._gate = threading.Event()
        self._gate.set()
        self._single_step = False
        self._dry_run = True

        self.profile: dict[str, Any] | None = None
        self.state = "空闲"
        # 界面用的“阶段块 / 当前等待什么”（和内部 state 分开，显示更稳定）
        self.phase = "空闲"
        self.step = 0
        self.detail = ""
        self.step_index = 0
        self.trips = 0
        self.wins = 0
        self.fails = 0
        self.shinies = 0
        # 本次运行（点一次「开始」算一次）的计数，和 profiles.json 里的历史账本分开
        self.session_trips = 0
        self.session_shinies = 0
        self.session_wins = 0
        self.session_fails = 0
        self.session_recoveries = 0
        self._safety_stop = False
        self._take_fail = False
        self._guard_stop = False
        self._settle_cursor_retry = False
        self._shiny_check_clear = False
        self._capture_waiting = False
        self._capture_wait_total = 0.0
        self._capture_wait_active_total = 0.0
        self.trip_started = 0.0
        self.trip_ended = 0.0        # 停下时冻结用时，别让计时器一直走
        self.session_started = 0.0   # 本次「开始」的时间（总用时）
        self.session_ended = 0.0
        self.stage_started = 0.0
        # 显示用计时从点「开始」/每趟开始即走，暂停不计；不再等「现在就出发」。
        self._ui_clock_started_at = 0.0
        self._session_ui_started_at = 0.0
        self._stage_ui_started_at = 0.0
        self._state_seen = ""
        self.last_result = ""
        self._door_missed = False
        self._dynamaxed = False          # 本场是否已经极巨化过（每场只能一次）
        self._move_sig = None            # 这只宝可梦已经导航到哪一招（游戏会记住）
        self.last_action = ""
        self.last_scores: dict[str, float] = {}
        self.last_error = ""
        self.frame: np.ndarray | None = None

    # ---------- 对外 ----------
    @property
    def running(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

    def status(self) -> dict[str, Any]:
        now = self._now()
        if self.state != self._state_seen:      # 阶段变了，重置阶段计时
            prev_seen = self._state_seen
            self._state_seen = self.state
            # 暂停只是冻结时钟，不能把当前阶段已经用掉的时间清零。
            # 采集等待是覆盖在阶段上的临时状态，进出都沿用原来的阶段计时。
            wait_overlay = self.state == "等待采集恢复" or prev_seen == "等待采集恢复"
            if self.state != "已暂停" and not wait_overlay:
                self.stage_started = now
                self._stage_ui_started_at = self._active_now() if self.running else 0.0
        active_now = self._active_now() if self.running else 0.0
        ui_started = float(getattr(self, "_ui_clock_started_at", 0.0) or 0.0)
        elapsed = 0
        if self.running and ui_started:
            ui_end = active_now
            elapsed = int(max(0.0, ui_end - ui_started))
        stage_ui_started = float(getattr(self, "_stage_ui_started_at", 0.0) or 0.0)
        stage_elapsed = (int(max(0.0, active_now - max(stage_ui_started, ui_started)))
                         if self.running and ui_started else 0)
        session_ui_started = float(getattr(self, "_session_ui_started_at", 0.0) or 0.0)
        session_elapsed = (int(max(0.0, active_now - session_ui_started))
                           if self.running and session_ui_started else 0)
        return {
            "running": self.running,
            "state": self.state,
            "phase": self.phase,
            "stage_step": int(self.step) if self.running else -1,
            "step_elapsed": round(self._now() - self.step_started, 1) if self.running and self.step_started else 0.0,
            # 进度按“当前阶段已过时间”实时算，而不是只等下一次按键才更新
            "progress": round(self._display_progress_pct(), 1) if self.running else round(float(getattr(self, "progress", 0.0)), 1),
            "timing_state": self._timing_state(),
            "timing_samples": int(
                len((self._timing_plan or {}).get("samples") or [])
                if self._timing_plan else ((self._timing_stats or {}).get("samples") or 0)
            ),
            "timing_total": round(float(
                (self._timing_plan or {}).get("total_s")
                if self._timing_plan else ((self._timing_stats or {}).get("total_s") or 0.0)
            ), 1),
            "timing_basis": "route" if self._timing_plan else ("history" if self._timing_stats else ""),
            "timing_done": bool(self._timing_finished),
            "detail": self.detail,
            "step": self.step_index,
            "trips": self.trips,
            "wins": self.wins,
            "fails": self.fails,
            "shinies": self.shinies,
            "recoveries": self.recoveries,
            "auto_recover": bool(self._auto_recover),
            "safety_stop": bool(self._safety_stop),
            "session_trips": self.session_trips,
            "session_shinies": self.session_shinies,
            "session_wins": self.session_wins,
            "session_fails": self.session_fails,
            "session_recoveries": self.session_recoveries,
            "elapsed": elapsed,
            "stage_elapsed": stage_elapsed,
            "session_elapsed": session_elapsed,
            "next_hint": self._next_hint(),
            "last_result": self.last_result,
            "dry_run": self._dry_run,
            "single_step": self._single_step,
            "paused": self._paused.is_set(),
            "finish_requested": bool(self._finish_requested),
            "last_action": self.last_action,
            "error": self.last_error,
            "scores": dict(sorted(self.last_scores.items(), key=lambda kv: kv[1], reverse=True)[:10]),
            "dialog": self.latest_dialog,
        }

    def _next_hint(self) -> str:
        """把当前阶段翻成「它接下来要干什么」。

        玩家真正关心的是下一步预期，而不是我内部叫第几步。
        """
        if not self.running:
            return "未开始"
        s = self.state or ""
        node = self.profile or {}
        if "等待后续" in s:
            return "等待下一次指令：选招 / 应援 / 捕获"
        if "捕获中" in s:
            return "已确认投球，等待捕获动画与结果"
        if "按照要求替换宝可梦" in s:
            return "按方案带走宝可梦，等待替换界面过去"
        if "继续前进" in s:
            return "沿路继续前进；遇到实际对话按安全规则推进"
        if "等待选择技能" in s:
            return "等待指令栏出现，准备按方案选择技能"
        if "战斗结束-不捕获" in s:
            return "按 ↓ 选「不捕捉」再按 A 离开"
        if "战斗结束-捕获" in s:
            return "进入球列表，按方案确认球种"
        if "按照要求投球" in s:
            return "确认目标球已选中，按 A 投球"
        if "进洞" in s:
            return "一路 A 推进 → 存档询问按「是」 → 目标列表选「不指定」"
        if "开房" in s or "洞口" in s:
            return "等「现在就出发」，点进去"
        if "租借" in s:
            return f"等轮到你，选第 {int(node.get('rental') or 1)} 只"
        if "等队友" in s:
            return "等其他人选完（最多 75 秒）"
        if "选路" in s:
            m = re.search(r"阶段\s*(\d+)", str(s)) or re.search(r"第\s*(\d+)\s*批", str(s))
            idx = int(m.group(1)) if m else 1
            nodes = node.get("nodes") or []
            route = int((nodes[idx - 1] if idx - 1 < len(nodes) else {}).get("route") or 1)
            return f"按方案选第 {route} 条路"
        if "选招" in s or "对战" in s:
            return "按方案出招"
        if "捕捉" in s:
            return "按方案投球 → 等替换界面（不换按 ↓ 选「维持现状」）"
        if "事件" in s:
            return "看是研究员还是背包客"
        if "结算·等提示" in s:
            return "等「捉到宝可梦了」→ 逐只查闪光"
        if "结算·等你操作" in s:
            return "在结算页，等你用虚拟按键操作（按到「辛苦了」自动继续）"
        if "收尾" in s:
            return "等「辛苦了」→ 按 A 回洞口"
        if "闪光·已停" in s:
            return "已停在闪光页，等你处理"
        if "最终" in s or "BOSS" in s or "神兽" in s:
            return "挑战神兽"
        if "结算" in s:
            take = str((node.get("settle") or {}).get("take") or "shiny")
            return "逐只查闪光 → 带走闪光" if take != "none" else "不做反应（等你操作）"
        return "推进中"

    def mark_shiny(self, boss: bool = False) -> int:
        """记一次闪光。

        boss=False：普通宝可梦闪光（进总闪光数）
        boss=True ：神兽闪光（单独计数，不混进普通闪光）
        """
        if boss:
            self.boss_shinies += 1
            self.log("warn", f"★★ 神兽闪光（累计 {self.boss_shinies} 次）")
            if self.on_stat:
                try:
                    self.on_stat("shiny_boss", self.profile or {})
                except Exception:  # noqa: BLE001
                    pass
            return self.boss_shinies
        self.session_shinies += 1
        self.shinies += 1
        self.log("warn", f"★ 普通宝可梦闪光（本次第 {self.session_shinies} 次）")
        if self.on_stat:
            try:
                self.on_stat("shiny", self.profile or {})
            except Exception:  # noqa: BLE001
                pass
        return self.session_shinies

    def start(self, profile: dict[str, Any], dry_run: bool = True, single_step: bool = False,
              resume: str = "") -> bool:
        if self.running:
            return False
        if self._thread is not None and self._thread.is_alive():
            self.log("warn", "上一个任务线程还没退出，先不能再开始（再点一次「停止」或等几秒）")
            return False
        self.profile = profile
        self._dry_run = bool(dry_run)
        self._single_step = bool(single_step)
        self._resume = str(resume or "").strip().lower()
        self._alive.set()
        self._finish_requested = False
        self._user_stop_requested = False
        self._paused.clear()
        self._pause_started = 0.0
        self._paused_total = 0.0
        self._gate.set()
        self.step_index = 0
        self.last_error = ""
        # 每次「开始」必须把上一轮的安全/恢复标志清掉，否则第二次开始会被
        # 旧的 _safety_stop/_take_fail 卡住，自动恢复也会被永久禁用。
        self._safety_stop = False
        self._boss_shiny_hit = False
        self._take_fail = False
        self._guard_stop = False
        self._early_settle = False
        self._room_failed = False
        self._room_fail_streak = 0
        self._timing_reset()
        # 启动任务即读取历史阶段模型；不依赖本趟先学一次，也不依赖固定 seed。
        try:
            self._timing_stats = timing_mod.stage_model(profile.get("timings") or [])
        except Exception:  # noqa: BLE001
            self._timing_stats = None
        # 每次「开始」清零本次计数，历史账本在 profiles.json 里不动
        self.session_trips = 0
        self.session_shinies = 0
        self.session_wins = 0
        self.session_fails = 0
        self.session_recoveries = 0
        self.session_started = self._now()   # 本次「开始」的总用时起点
        self.session_ended = 0.0
        self.trip_started = 0.0
        self.trip_ended = 0.0
        self.stage_started = 0.0
        ui_started = self._active_now()
        self._ui_clock_started_at = ui_started
        self._stage_ui_started_at = ui_started
        self._session_ui_started_at = ui_started
        self._reset_ui_progress_at(ui_started)
        self._state_seen = ""
        self.last_result = ""
        # ===== 铁律（用户要求写死在日志里，任何一趟都能在日志开头看到）=====
        self.log("warn", "【铁律】① 神兽闪光 → 立即停手、不按任何键：开关开=退出程序，开关关=停在详情页")
        self.log("warn", "【铁律】② 神兽没闪 → 绝不带走神兽；普通闪带走失败=按卡住处理（退游戏重进继续刷）")
        self.log("warn", "【铁律】③ 性能优先：过载先保护暂歇，持续过载 / 长时间没动作才安全停止")
        self._thread = threading.Thread(target=self._run, daemon=True, name="engine")
        self._thread.start()
        self._dlg_stop.clear()
        if self._dlg_thread is None or not self._dlg_thread.is_alive():
            self._dlg_thread = threading.Thread(target=self._dialog_watch_loop, daemon=True,
                                                name="dialog-watch")
            self._dlg_thread.start()
        return True

    def stop(self, user: bool = True) -> None:
        self._dlg_stop.set()
        # 保护看门狗也会调 stop() 来停线程；那不是用户主动停止，仍需发送停机兜底邮件。
        if user:
            self._user_stop_requested = True
        self._alive.clear()
        self._finish_requested = False
        self._gate.set()
        self._paused.clear()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=5)
        # 只有确认线程真的退出了才清空；否则保留引用，start() 会拒绝再开，
        # 避免新旧两个状态机同时按同一个手柄。
        if self._thread is not None and not self._thread.is_alive():
            self._thread = None
        self.session_ended = self._now()
        self.state = "已停止"

    def request_finish(self) -> bool:
        """结束停止：完成当前这一趟（查闪、结算、回到洞口）后不再开始下一趟。"""
        if not self.running:
            return False
        self._finish_requested = True
        # 若当前只是负载保护暂歇，先放行让它把这一趟收尾；保护逻辑仍可再次介入。
        if self._paused.is_set():
            self.resume()
        self.log("info", "【结束停止】已请求：完成当前这一趟、检查闪光并结算回洞口后停止，不再开始下一趟")
        return True

    def pause(self) -> None:
        if not self._paused.is_set():
            self._pause_started = time.perf_counter()
        self._paused.set()
        self.state = "已暂停"

    def resume(self) -> None:
        if self._paused.is_set() and self._pause_started:
            self._paused_total += time.perf_counter() - self._pause_started
            self._pause_started = 0.0
        self._paused.clear()

    def step(self) -> None:
        """单步模式下放行一个动作。"""
        self._gate.set()

    # ---------- 日志 ----------
    def log(self, level: str, message: str, **data) -> None:
        if self.on_log:
            self.on_log(level, message, **data)

    # ---------- 基础等待 ----------
    def _check(self) -> None:
        self._track_step()
        while True:
            if not self._alive.is_set():
                raise StopRequested
            if self._paused.is_set():
                time.sleep(0.2)
                continue
            # 没有新帧时保持线程存活并原地等待，不自动停止、不盲按；采集恢复后自动继续。
            # 结算阶段会在 1.2 秒没有新鲜画面时主动进入同一个等待；这里负责兜住其它阶段。
            if (not getattr(self, "_capture_waiting", False)
                    and self._capture_unavailable(CAPTURE_STALE_WAIT)):
                self._wait_for_capture_recovery("采集画面没有新帧")
                continue
            return

    def _capture_unavailable(self, max_age: float) -> bool:
        """当前采集是否没有可用新帧；没有 capture 的纯逻辑测试按“可用”处理。"""
        cap = getattr(self, "capture", None)
        if cap is None:
            return False
        try:
            if bool(getattr(cap, "nosignal", False)):
                return True
            return float(cap.stale()) > float(max_age)
        except (AttributeError, TypeError, ValueError):
            return False

    def _now(self) -> float:
        """可冻结的逻辑时钟：采集断帧等待的时长不计入任何阶段超时。"""
        return time.time() - float(getattr(self, "_capture_wait_total", 0.0) or 0.0)

    def _wait_for_capture_recovery(self, reason: str = "采集画面没有新帧") -> None:
        """保持引擎运行并等待采集恢复；等待期间不识别、不按键、不触发自动停机。

        进入时只记一条 warn，恢复时只记一条 info。等待时长会同时从 `_now()` 和 UI 的
        active clock 里扣掉，采集恢复后原来那些阶段超时不会因为这段等待被一次性判过期。
        """
        if getattr(self, "_capture_waiting", False):
            return
        prev_state = str(getattr(self, "state", "") or "")
        prev_phase = str(getattr(self, "phase", "") or "")

        wait_wall_start = time.time()
        wait_perf_start = time.perf_counter()
        base_wait = float(getattr(self, "_capture_wait_total", 0.0) or 0.0)
        base_wait_active = float(getattr(self, "_capture_wait_active_total", 0.0) or 0.0)
        paused_event = getattr(self, "_paused", None)
        alive_event = getattr(self, "_alive", None)
        base_paused = float(getattr(self, "_paused_total", 0.0) or 0.0)

        def is_alive() -> bool:
            return bool(alive_event.is_set()) if alive_event is not None else True

        def is_paused() -> bool:
            return bool(paused_event.is_set()) if paused_event is not None else False

        def sync_clocks() -> None:
            now_wall = time.time()
            self._capture_wait_total = base_wait + max(0.0, now_wall - wait_wall_start)
            now_perf = time.perf_counter()
            paused_since = max(
                0.0, float(getattr(self, "_paused_total", 0.0) or 0.0) - base_paused
            )
            pause_started = float(getattr(self, "_pause_started", 0.0) or 0.0)
            if is_paused() and pause_started:
                paused_since += max(0.0, now_perf - pause_started)
            self._capture_wait_active_total = base_wait_active + max(
                0.0, now_perf - wait_perf_start - paused_since
            )

        self._capture_waiting = True
        self.state = "等待采集恢复"
        sync_clocks()
        try:
            stale = 0.0
            try:
                stale = max(0.0, float(self.capture.stale()))
            except (AttributeError, TypeError, ValueError):
                pass
            self.log(
                "warn",
                f"{reason}（已约 {stale:.1f} 秒没有新帧）→ 保持运行，暂停识别与按键，等待采集恢复",
            )
            while True:
                # 等待期间仍响应手动停止，但不调用 _check，避免递归进入这里。
                if not is_alive():
                    raise StopRequested
                # 每次重新取帧，避免命中等待前的旧缓存；只有真正的新鲜画面才恢复。
                self._frame_cache = None
                self._frame_cache_at = 0.0
                if self._frame() is not None:
                    break
                sync_clocks()
                time.sleep(CAPTURE_RECOVERY_POLL_S)
                sync_clocks()
        finally:
            sync_clocks()
            self._capture_waiting = False

        waited = max(0.0, time.time() - wait_wall_start)
        self.state = "已暂停" if is_paused() else prev_state
        self.phase = prev_phase
        self.detail = f"采集画面已恢复，自动继续（等待约 {waited:.0f} 秒）"
        self.log("info", f"采集画面已恢复（等待约 {waited:.0f} 秒）→ 自动继续")

    def _sleep(self, ms: int) -> None:
        end = self._now() + ms / 1000.0
        while self._now() < end:
            self._check()
            time.sleep(min(0.1, max(0.01, end - self._now())))

    def say(self, text: str) -> None:
        """界面“当前在等什么”的播报（同时写进日志）。"""
        self.detail = str(text or "")
        self.log("act", text)

    _STEP_BOUNDS = (7.2, 29.4, 52.9, 70.7, 100.0)
    _STEP_SECONDS = (47.0, 145.0, 153.0, 116.0, 191.0)
    # 单行、字大、常用于动画复杂背景上反复试探的 ROI：只跑识别模型，绕过昂贵的文字检测器。
    # 多行/宽区域/竖排/菜单布局（swap_opt、summary_panel、settle_title、route_prompt_wide、
    # dynamax_btn 等）仍走完整流水线，保持原有准确性和版式适配。
    _OCR_REC_ONLY_ROIS = frozenset((
        "reward_title", "reward_next", "ball_name", "battle_escape", "lan_option_title",
    ))

    def _progress_group(self) -> tuple[str, str, str, str]:
        """返回 (boss, seed, config_hash, 日志文件路径)。按 boss/seed/配置 分组。"""
        cached = getattr(self, "_prog_group_cache", None)
        if cached:
            return cached
        import hashlib
        import json as _json
        import re as _re
        prof = self.profile or {}
        boss = _re.sub(r'[\\/:*?"<>|]', "_", str(prof.get("name") or "未知"))[:24] or "未知"
        seed = _re.sub(r'[\\/:*?"<>|]', "_", str(prof.get("seed") or "random"))[:24] or "random"
        raw = _json.dumps(prof, sort_keys=True, ensure_ascii=False, default=str)
        cfg = hashlib.sha1(raw.encode("utf-8")).hexdigest()[:10]
        out = paths.logs_dir() / "steps" / boss
        try:
            out.mkdir(parents=True, exist_ok=True)
            meta = out / f"{seed}_{cfg}.profile.json"
            if not meta.exists():
                meta.write_text(_json.dumps(prof, ensure_ascii=False, indent=2, default=str),
                                encoding="utf-8")
        except Exception:  # noqa: BLE001
            pass
        result = (boss, seed, cfg, str(out / f"{seed}_{cfg}.jsonl"))
        self._prog_group_cache = result
        return result

    def _progress_pct(self) -> float:
        """按已学习时间轴平滑算进度；没学习过就退回粗粒度估算。"""
        if self._timing_started:
            if self._timing_finished:
                return 100.0
            if self._timing_plan:
                try:
                    now_elapsed = self._active_now() - self._timing_started_at
                    last_elapsed = max(0.0, self._timing_last_at - self._timing_started_at)
                    p = timing_mod.progress_pct(
                        self._timing_plan, self._timing_ops,
                        now_elapsed, last_elapsed, False)
                    if p is not None:
                        return round(min(99.0, max(0.0, p)), 1)
                except Exception:  # noqa: BLE001
                    self._timing_plan = None
                    self._timing_mismatch = True
            if getattr(self, "_timing_stats", None):
                try:
                    now_elapsed = self._active_now() - self._timing_started_at
                    p = timing_mod.stage_progress_pct(
                        self._timing_stats, self._timing_ops, self._timing_times, now_elapsed, False)
                    if p is not None:
                        return round(min(99.0, max(0.0, p)), 1)
                except Exception:  # noqa: BLE001
                    # 历史统计只用于展示，坏数据自动退回原来的粗估。
                    self._timing_stats = None
        # 点开始后到「现在就出发」之前也走下面的粗估计时；
        # 不能在这里回 0，否则实机上开头十几秒百分比与秒数都像坏了一样停住。
        # 第一次运行/时间轴不匹配：沿用原来的五段粗估。
        step = max(0, min(4, int(getattr(self, "step", 0))))
        lo = 0.0 if step == 0 else self._STEP_BOUNDS[step - 1]
        hi = self._STEP_BOUNDS[step]
        exp = self._STEP_SECONDS[step] or 1.0
        started = float(getattr(self, "step_started", 0.0) or 0.0)
        rough_started = float(getattr(self, "_step_started_active", 0.0) or 0.0)
        if rough_started:
            frac = min(1.0, max(0.0, (self._active_now() - rough_started) / exp))
        else:
            frac = 0.0 if not started else min(1.0, max(0.0, (self._now() - started) / exp))
        pct = lo + frac * (hi - lo)
        if any(w in str(getattr(self, "phase", "")) for w in ("结算", "收尾")):
            pct = max(pct, 96.0)
        return round(min(99.0, pct), 1)

    def _display_progress_pct(self) -> float:
        """仅给界面显示的单调进度：启动/换趟即从粗估起步，切到学习时间轴时不回跳。"""
        try:
            raw = float(self._progress_pct())
        except Exception:  # noqa: BLE001
            raw = 0.0
        prev = float(getattr(self, "_progress_floor", 0.0) or 0.0)
        val = round(max(0.0, min(100.0, max(prev, raw))), 1)
        self._progress_floor = val
        return val

    def _reset_ui_progress_at(self, ui_started: float) -> None:
        """新一轮开始：清掉上一轮阶段/粗估起点，避免旧“收尾”把新局直接抬到 96%。

        只重置界面展示字段，不改动自动化的按键/等待逻辑和已学习的时间轴文件。
        """
        self.state = f"{self._stage_name(1)}·准备中"
        self.phase = "准备"
        self.step = 0
        self.detail = ""
        self.step_started = self._now()
        self._step_started_active = ui_started
        self.progress = 0.0
        self._progress_at = 0.0
        self._progress_floor = 0.0

    # ---------- 进度时间轴（只影响 UI，不影响控制） ----------
    def _active_now(self) -> float:
        """不含暂停和采集等待时间的单调时钟（只影响 UI/进度）。"""
        now = time.perf_counter()
        paused_now = now - self._pause_started if self._paused.is_set() and self._pause_started else 0.0
        waited = float(getattr(self, "_capture_wait_active_total", 0.0) or 0.0)
        return now - self._paused_total - paused_now - waited

    def _timing_state(self) -> str:
        if self.running:
            if not self._timing_started:
                if getattr(self, "_timing_resume", False):
                    return "rough"
                return "preparing"
            if self._timing_finished:
                return "done"
            if self._timing_plan:
                return "learned"
            if getattr(self, "_timing_stats", None):
                return "learned"
            return "mismatch" if self._timing_mismatch else "rough"
        return "done" if self._timing_finished else "idle"

    def _timing_reset(self) -> None:
        self._timing_started = False
        self._timing_finished = False
        self._timing_failed = False
        self._timing_outcome = ""
        self._timing_seed = ""
        self._timing_cfg = ""
        self._timing_started_at = 0.0
        self._timing_last_at = 0.0
        self._timing_ops = []
        self._timing_times = []
        self._timing_plan = None
        self._timing_stats = None
        self._timing_plan_idx = 0
        self._timing_turn = 0
        self._timing_finished_at = 0.0
        self._timing_mismatch = False
        self._timing_resume = False
        self._ui_clock_started_at = 0.0
        self._stage_ui_started_at = 0.0
        self._progress_floor = 0.0

    def _timing_begin(self) -> None:
        """开始位置：在洞口按下「现在就出发」的那一刻。"""
        if self._timing_started or self._timing_finished:
            return
        try:
            self._timing_resume = False
            depart_at = self._active_now()
            if not getattr(self, "_session_ui_started_at", 0.0):
                self._session_ui_started_at = depart_at
            # elapsed / 阶段时钟从点开始就在走，到「现在就出发」时不再重置到 0。
            if not getattr(self, "_ui_clock_started_at", 0.0):
                self._ui_clock_started_at = depart_at
            if not getattr(self, "_stage_ui_started_at", 0.0):
                self._stage_ui_started_at = depart_at
            prof = self.profile or {}
            self._timing_seed = timing_mod.normalize_seed(prof.get("seed"))
            self._timing_cfg = timing_mod.config_fingerprint(prof)
            self._timing_started_at = depart_at
            self._timing_last_at = self._timing_started_at
            self._timing_started = True
            self._timing_plan = timing_mod.select_plan(
                prof.get("timings") or [], self._timing_seed, self._timing_cfg
            ) if self._timing_seed else None
            # 阶段耗时模型是同一方案跨 seed/路线/事件、跨重启累积的历史中位数；
            # 即使没有精确路径样本，也能立刻用于进度和总时长/剩余时间估算。
            self._timing_stats = timing_mod.stage_model(prof.get("timings") or [])
            self._timing_plan_idx = 0
            self._timing_mark("start", "开始")
            self.log("info", "【进度】计时开始（按下了现在就出发）")
        except Exception:  # noqa: BLE001
            # 计时只是 UI 辅助：任何异常都不能拦住自动化。
            self._timing_started = False
            self._timing_plan = None
            self._timing_ops = []
            self._timing_times = []

    def _timing_mark(self, op_id: str, label: str) -> None:
        if not self._timing_started or self._timing_finished:
            return
        try:
            now = self._active_now()
            self._timing_ops.append({"id": op_id, "label": label})
            self._timing_times.append(round(max(0.0, now - self._timing_started_at), 3))
            self._timing_last_at = now
            if self._timing_plan:
                p_ops = self._timing_plan.get("ops") or []
                if (self._timing_plan_idx < len(p_ops)
                        and str(p_ops[self._timing_plan_idx].get("id") or "") == op_id):
                    self._timing_plan_idx += 1
                else:
                    # 路线/事件/操作序列不一样：本次退回粗估，绝不套错时间轴。
                    self._timing_plan = None
                    self._timing_plan_idx = 0
                    self._timing_mismatch = True
        except Exception:  # noqa: BLE001
            self._timing_plan = None
            self._timing_mismatch = True

    def _timing_finish(self, outcome: str) -> None:
        """结束位置：最终结算需要按 A 带走 / B 不带走时。"""
        if not self._timing_started or self._timing_finished:
            return
        try:
            label = "结束·带走" if outcome == "take" else "结束·不带走"
            self._timing_mark("finish." + outcome, label)
            self._timing_finished_at = self._active_now()
            self._timing_outcome = outcome
            self.log("info", f"【进度】计时结束（{label}）")
        except Exception:  # noqa: BLE001
            self._timing_plan = None
        self._timing_finished = True

    def _timing_fail(self) -> None:
        self._timing_failed = True

    def _timing_commit(self, profile: dict[str, Any] | None = None) -> None:
        """时间轴写入永远不能影响自动化；出任何错都静默放弃本次学习。"""
        try:
            self._timing_commit_impl(profile)
        except Exception:  # noqa: BLE001
            pass

    def _timing_commit_impl(self, profile: dict[str, Any] | None = None) -> None:
        """只保存正常结算且按 B 不带走的完整样本。"""
        if (not self._timing_started or not self._timing_finished
                or self._timing_failed or self._timing_outcome != "leave"
                or not self._timing_times):
            return
        prof = profile if isinstance(profile, dict) else (self.profile or {})
        total = self._timing_times[-1]
        if total <= 0.5:
            return
        sample = {
            "ops": list(self._timing_ops),
            "times": list(self._timing_times),
            "total": total,
        }
        rows = list(prof.get("timings") or [])
        if self._timing_seed:
            rows = timing_mod.add_sample(rows, sample, self._timing_seed, self._timing_cfg)
        rows = timing_mod.add_stage_sample(rows, self._timing_ops, self._timing_times)
        prof["timings"] = rows
        self._timing_stats = timing_mod.stage_model(rows)
        path = timing_mod.path_fingerprint(self._timing_ops)
        sample_count = next(
            (len(x.get("samples") or []) for x in rows if x.get("path") == path), 0
        )
        stage_count = int((self._timing_stats or {}).get("samples") or 0)
        try:
            if self.on_timing:
                self.on_timing(prof, rows)
            self.log("info", "【进度】已保存一次正常结算时间轴"
                             f"（同类路线 {sample_count} 次 / 历史阶段 {stage_count} 趟）")
        except Exception:  # noqa: BLE001
            pass

    def _update_progress(self) -> None:
        """进度只在“距上次更新满 5 秒后的第一次操作”时重算，避免每帧抖动。"""
        now = self._now()
        if not self._progress_at or now - self._progress_at >= 5.0:
            self.progress = self._progress_pct()
            self._progress_at = now

    def _log_action(self, action: str) -> None:
        """把每次按键/识别操作写进“boss+seed+配置”分组的详细进度日志。"""
        self._update_progress()
        if not action or getattr(self, "_dry_run", False):
            return
        try:
            import json as _json
            boss, seed, cfg, path = self._progress_group()
            rec = {
                "time": time.strftime("%Y-%m-%d %H:%M:%S"),
                "kind": "action",
                "boss": boss,
                "species": (self.profile or {}).get("species"),
                "seed": seed,
                "config": cfg,
                "trip": int(self.trips) + 1,
                "step": int(getattr(self, "step", 0)),
                "phase": str(getattr(self, "phase", "")),
                "action": str(action)[:120],
                "progress": self._progress_pct(),
                "step_elapsed": round(self._now() - (self.step_started or self._now()), 1),
            }
            with open(path, "a", encoding="utf-8") as fh:
                fh.write(_json.dumps(rec, ensure_ascii=False) + "\n")
        except Exception:  # noqa: BLE001
            pass

    def _track_step(self) -> None:
        """记录每次“进度段”切换：按 boss/seed/配置 分组写 JSONL，带时间戳和本段耗时。"""
        now = self._now()
        cur = int(getattr(self, "step", 0))
        prev = getattr(self, "_tracked_step", None)
        if prev is None:
            self._tracked_step = cur
            self._tracked_at = now
            self.step_started = now
            self._step_started_active = self._active_now()
            return
        if cur == prev:
            return
        dur = max(0.0, now - (self._tracked_at or now))
        try:
            import json as _json
            boss, seed, cfg, path = self._progress_group()
            rec = {
                "time": time.strftime("%Y-%m-%d %H:%M:%S"),
                "kind": "step",
                "boss": boss,
                "species": (self.profile or {}).get("species"),
                "seed": seed,
                "config": cfg,
                "trip": int(self.trips) + 1,
                "step": cur,
                "phase": str(getattr(self, "phase", "")),
                "duration_s": round(dur, 1),
                "progress": self._progress_pct(),
            }
            with open(path, "a", encoding="utf-8") as fh:
                fh.write(_json.dumps(rec, ensure_ascii=False) + "\n")
        except Exception:  # noqa: BLE001
            pass
        self._tracked_step = cur
        self._tracked_at = now
        self.step_started = now
        self._step_started_active = self._active_now()

    def _notify(self, kind: str, name: str = "", score: float = 0.0,
                boss: bool = False, extra: str = "", image: str = "") -> None:
        """把“出闪/检查未完成”交给 app 发通知；绝不按键、绝不影响停手。"""
        if not self.on_notify:
            return
        key = (kind, name, int(float(score)), bool(boss))
        if key in getattr(self, "_notified", set()):
            return
        try:
            self._notified.add(key)
        except Exception:  # noqa: BLE001
            pass
        try:
            self.on_notify(kind, name, float(score), bool(boss), str(extra), str(image or ""))
        except Exception as exc:  # noqa: BLE001
            self.log("warn", f"通知失败：{exc}")

    def _frame(self) -> np.ndarray | None:
        # 0.12 秒内的取帧复用同一份：一次识别里会连续取好几帧，
        # 每帧拷贝 6MB 太浪费（OCR/模板都是只读）。
        now = self._now()
        if getattr(self, "_frame_cache", None) is not None and now - self._frame_cache_at < 0.12:
            return self._frame_cache
        # 只认新鲜帧：采集卡偶尔掉帧，用过期画面做判断会点错。
        # 原来是 2.0 秒——按键后立刻 OCR 很可能读到 2 秒前的画面（"看不清光标"的根源），
        # 收到 1.2 秒：正常的 30/60fps 采集卡每帧只要 16~33ms，1.2 秒已经足够宽容。
        frame = self.capture.fresh_frame(max_age=1.2)
        if frame is not None:
            self.frame = frame
            # 画面变了才换 token：OCR 结果按 token 缓存，静态界面不用每轮重跑
            try:
                # 32 倍下采样：NPC 的小动作、光标闪烁会被平均掉，
                # 只有真正换页（对话/列表/匹配界面）才超过阈值
                small = frame[::32, ::32].astype(np.int16)
                if self._last_small is not None and small.shape == self._last_small.shape:
                    if float(np.abs(small - self._last_small).mean()) > 6.0:
                        self._frame_tok += 1
                        self._last_small = small
                else:
                    self._frame_tok += 1
                    self._last_small = small
            except Exception:  # noqa: BLE001
                self._frame_tok += 1
            self._frame_cache = frame
            self._frame_cache_at = now
        return frame

    def _scores(self, keys) -> dict[str, float]:
        frame = self._frame()
        if frame is None:
            return {}
        results = self.templates.match_many(frame, keys)
        return {k: r.score for k, r in results.items()}

    def _hit(self, keys, threshold: float | None = None) -> tuple[str, float]:
        self._last_activity = self._now()
        frame = self._frame()
        if frame is None:
            return "", 0.0
        results = self.templates.match_many(frame, keys)
        self.last_scores = {k: r.score for k, r in results.items()}
        best_key, best_score = "", 0.0
        for key, res in results.items():
            limit = threshold if threshold is not None else self.templates.threshold(key)
            if res.score >= limit and res.score > best_score:
                best_key, best_score = key, res.score
        return best_key, best_score

    def wait_for(self, keys, timeout: float, poll: float = 0.15,
                 fallback_key: str | None = None, fallback_every: float = 0.0,
                 confirm: int = 1) -> str:
        """等某个标签命中；可选每 fallback_every 秒按一次 fallback_key 推进。

        confirm > 1 表示要连续这么多帧都命中才认——页面切换动画会产生
        只有一帧的假命中，靠连续帧过滤比抬高单帧阈值安全。
        """
        deadline = self._now() + timeout
        next_press = self._now() + fallback_every
        streak_key, streak = "", 0
        while self._now() < deadline:
            self._check()
            key, score = self._hit(keys)
            if key:
                streak = streak + 1 if key == streak_key else 1
                streak_key = key
                if streak >= max(1, confirm):
                    self.log("see", f"匹配·{key} 命中（{score:.0f} 分，阈值 {self.templates.threshold(key)}）"
                                    + (f"，连续 {streak} 帧" if confirm > 1 else ""))
                    return key
            else:
                streak_key, streak = "", 0
            if fallback_key and fallback_every > 0 and self._now() >= next_press:
                self.press(fallback_key, note="推进")
                next_press = self._now() + fallback_every
            time.sleep(poll)
        # 超时：把这几张标签当前的最高分报出来，能立刻看出是「没到页面」还是「模板不准」
        top = max(((k, v) for k, v in self.last_scores.items() if k in keys),
                  key=lambda kv: kv[1], default=("", 0.0))
        self.log("warn",
                 f"匹配 {timeout:.0f}s 内未命中「{'/'.join(keys)}」"
                 + (f"，其中「{top[0]}」最高 {top[1]:.0f} 分（阈值 {self.templates.threshold(top[0])}）"
                    if top[0] else "，期间没有取到画面"))
        return ""

    # ---------- OCR 判页 ----------
    def _see_ok(self, roi: str, hit: str, info: dict) -> None:
        """识别命中：记下「看哪块 → 看到哪个词 → 置信度/耗时」，这是判页的直接依据。"""
        self.log("see",
                 f"识图·{roi_label(roi)} 命中「{hit}」"
                 f"（{info.get('score', 0):.2f} / {info.get('ms', 0):.0f}ms）")

    def _see_miss(self, roi: str, keywords, info: dict, why: str = "超时") -> None:
        """识别没命中：把实际读到的原文写出来，否则没法判断是没到页面还是认错了字。"""
        want = "/".join(keywords)
        raw = str(info.get("raw") or "").strip()
        if raw:
            self.log("warn", f"识图·{roi_label(roi)} {why}未命中「{want}」，实际读到「{raw[:30]}」"
                             f"（{info.get('score', 0):.2f}）")
        else:
            self.log("warn", f"识图·{roi_label(roi)} {why}未命中「{want}」，这块区域没有读出任何字")

    def _ocr_text(self, roi: str, invert: bool = False) -> str:
        frame = self._frame()
        if frame is None:
            return ""
        return self.ocr.text(frame, ROI.get(roi), invert=invert)

    def _ocr_here(self, roi: str, keywords, invert: bool = False,
                  auto_invert: bool = False, force: bool = False) -> str:
        self._last_activity = self._now()
        frame = self._frame()
        if frame is None:
            return ""
        # 画面没换 token 就复用上次结果：静态界面上不用每轮都跑 OCR
        key = (roi, tuple(keywords) if not isinstance(keywords, str) else keywords,
               invert, auto_invert, self._frame_tok)
        if not force and key == self._ocr_key:
            return self._ocr_val
        info = self.ocr.probe(frame, ROI.get(roi), keywords, invert=invert,
                              auto_invert=auto_invert,
                              rec_only=roi in self._OCR_REC_ONLY_ROIS)
        self._last_see[roi] = info
        hit = str(info.get("hit") or "")
        self._ocr_key, self._ocr_val = key, hit
        return hit

    def _wait_ocr(self, roi: str, keywords, timeout: float, poll: float = 0.2,
                  confirm: int | None = None, quiet: bool = False) -> str:
        """等某块区域出现某个关键词，命中返回关键词，超时返回空串。

        quiet=True 用于「试探性」等待（比如按完准备就绪看有没有进租借页），
        超时是正常分支，不该在日志里刷一条警告。
        """
        need = self._confirm_frames if confirm is None else max(1, confirm)
        deadline = self._now() + timeout
        streak_key, streak = "", 0
        while self._now() < deadline:
            self._check()
            hit = self._ocr_here(roi, keywords)
            if hit:
                streak = streak + 1 if hit == streak_key else 1
                streak_key = hit
                if streak >= need:
                    self._see_ok(roi, hit, self._last_see.get(roi, {}))
                    return hit
            else:
                streak_key, streak = "", 0
            time.sleep(poll)
        # quiet=True 表示「试探性等待」，超时是正常分支：既不刷警告，
        # 也绝不能引用只在非 quiet 分支里赋值的 _last（那样会抛 UnboundLocalError，
        # 直接把整个状态机打断）。
        if not quiet:
            _last = self._last_see.get(roi, {}) or {}
            self.log("see", f"{roi} 超时：实际读到 {(_last.get('text') or '空')!r}，"
                            f"想找 {list(keywords)}")
            self._see_miss(roi, keywords, self._last_see.get(roi, {}),
                           why=f"{timeout:.0f}s ")
        return ""

    def _hit_gone(self, keys, timeout: float = 3.0) -> bool:
        """等这几块模板都消失（= 这一页真的过去了）。"""
        end = self._now() + timeout
        while self._now() < end:
            if not self._hit(keys)[0]:
                return True
            self._sleep(250)
        return False

    def _ocr_gone(self, roi: str, keywords, timeout: float = 3.0) -> bool:
        """等某块 ROI 读不到这些词（= 这一页真的过去了）。"""
        end = self._now() + timeout
        while self._now() < end:
            if not self._ocr_here(roi, keywords):
                return True
            self._sleep(250)
        return False

    def _wait_text(self, roi: str, keywords, timeout: float, press: str | None = None,
                   gap: float = 1.2, poll: float = 0.15, confirm: int | None = None) -> str:
        """等某块区域出现关键词；等的时候可以每 gap 秒按一次键推进对话。"""
        need = self._confirm_frames if confirm is None else max(1, confirm)
        deadline = self._now() + timeout
        next_press = self._now() + gap
        streak_key, streak = "", 0
        while self._now() < deadline:
            self._check()
            hit = self._ocr_here(roi, keywords)
            if hit:
                streak = streak + 1 if hit == streak_key else 1
                streak_key = hit
                if streak >= need:
                    self._see_ok(roi, hit, self._last_see.get(roi, {}))
                    return hit
            else:
                streak_key, streak = "", 0
            if press and self._now() >= next_press:
                self.press(press, note="推进", wait_ms=0)
                next_press = self._now() + gap
            time.sleep(poll)
        self._see_miss(roi, keywords, self._last_see.get(roi, {}),
                       why=f"{timeout:.0f}s ")
        return ""

    def press(self, buttons: str, note: str = "", wait_ms: int = 0, hold_ms: int = 90) -> None:
        # 最后一道统一安全闸：神兽闪/安全停止后，无论调用方是谁都发不出按键。
        # 正常新一轮只能在用户明确调用 start() 后重新开始，start() 才会重置标记。
        if self._safety_stop or self._boss_shiny_hit:
            raise StopRequested
        self._last_activity = self._now()
        self._check()
        # 最后一道采集安全闸：没有新鲜画面时不发送任何按键，原地等采集恢复。
        frame_getter = getattr(self, "_frame", None)
        if (getattr(self, "capture", None) is not None
                and callable(frame_getter) and frame_getter() is None):
            self._wait_for_capture_recovery("按键前没有新鲜画面")
            self._check()
        if self._single_step:
            self._gate.clear()
            self.state = f"{self._current_stage_name()}·单步等待：{buttons}" + (f"（{note}）" if note else "")
            while not self._gate.is_set():
                if not self._alive.is_set():
                    raise StopRequested
                time.sleep(0.1)
        self.step_index += 1
        self.last_action = f"{buttons}" + (f"（{note}）" if note else "")
        if self._dry_run:
            self.log("dry", f"[演练] 按键 {self.last_action}", step=self.step_index)
        else:
            recovered_before = int(getattr(self.pad, "recovery_count", 0))
            self.pad.press(buttons, ms=hold_ms)
            if int(getattr(self.pad, "recovery_count", 0)) > recovered_before:
                self.log("warn", "手柄蓝牙瞬断一次 → 已自动重新找板子并补发本次按键")
            self.log("act", f"按键 {self.last_action}", step=self.step_index)
        self._log_action(note or buttons)
        if wait_ms:
            self._sleep(int(wait_ms * getattr(self, "_speed", 1.0)))

    def _dialog_text(self) -> str:
        return _dlg_norm((self.latest_dialog or {}).get("text") or "")

    def _wait_dialog_text(self, words, timeout: float) -> bool:
        end = self._now() + timeout
        while self._now() < end:
            t = self._dialog_text()
            if any(w in t for w in words):
                return True
            self._sleep(120)
        return False

    def _press_step(self, key: str = "A", note: str = "推进对话", timeout: float = 2.0) -> bool:
        """稳健按键：按一次，等对话框换句；换句了返回 True，超时返回 False（不重按）。"""
        prev = self._dlg_seq
        self.press(key, note=note, wait_ms=250)
        end = self._now() + timeout
        while self._now() < end:
            self._check()
            if self._dlg_seq != prev:
                return True
            self._sleep(100)
        return False

    def _press_step_probe(self, key: str, note: str, timeout: float,
                          probe: Callable[[], bool]) -> bool:
        """按一次，然后「对话换句」或「probe 命中」任一发生就立刻返回。

        用途：推进对话时，菜单/白面板一出现就该马上回主循环去识别，
        不需要等满 timeout。原来那种「按一下等满 2 秒」就是洞口顿 5 秒的主因。
        """
        prev = self._dlg_seq
        self.press(key, note=note, wait_ms=200)
        end = self._now() + timeout
        n = 0
        while self._now() < end:
            self._check()
            if self._dlg_seq != prev:
                return True
            n += 1
            if n % 2 == 0 and probe():     # 隔一次查，别把 1080p 拷贝做成每 100ms 一次
                return True
            self._sleep(100)
        return False

    # ---------- 统一原语：先确认 → 等稳定 → 按键 → 再确认 ----------
    # 规矩：锚点没出现就一个键都不按；按完必须验证；验证不过只重按同一个键一次，
    # 绝不顺手补方向键（补一下就可能把光标挪到神兽、或在菜单里选中「带走」）。
    def _roi_ok(self, roi: str, keywords, invert: bool = False) -> Callable[[], bool]:
        return lambda: bool(self._ocr_here(roi, keywords, invert=invert))

    def _await(self, cond: Callable[[], bool], timeout: float, poll_ms: int = 150) -> bool:
        end = self._now() + timeout
        while self._now() < end:
            self._check()
            if cond():
                return True
            self._sleep(poll_ms)
        return False

    def _await_gone(self, cond: Callable[[], bool], timeout: float, poll_ms: int = 150) -> bool:
        end = self._now() + timeout
        while self._now() < end:
            self._check()
            if not cond():
                return True
            self._sleep(poll_ms)
        return False

    def _stable(self, quiet_ms: int = 280, timeout: float = 2.0) -> bool:
        """画面稳定：连续 quiet_ms 内帧 token 不再变化。

        按键前先等这一下，专治「动画没播完就按」。注意光标闪烁、血条抖动
        会被 32 倍下采样抹平，所以小动画不会被误判成"还在变"。
        """
        end = self._now() + timeout
        tok = self._frame_tok
        last_change = self._now()
        while self._now() < end:
            self._check()
            self._frame()          # 触发 token 更新
            if self._frame_tok != tok:
                tok = self._frame_tok
                last_change = self._now()
            elif (self._now() - last_change) * 1000.0 >= quiet_ms:
                return True
            self._sleep(60)
        return False

    def press_when(self, key: str, anchor, expect=None, note: str = "",
                   timeout: float = 3.0, retry: int = 1, wait_ms: int = 400,
                   dump_tag: str = "", settle_ms: int = 280) -> bool:
        """先确认锚点 → 等画面稳定 → 按键 → 验证结果。

        anchor / expect 可以是 (roi, keywords) 元组，也可以是 callable() -> bool。
        expect 为 None 时，用「锚点消失」当作这一步生效。
        锚点不成立：一个键都不按，存图后返回 False（由调用方决定停下还是换路）。
        """
        cond = anchor if callable(anchor) else (lambda: bool(self._ocr_here(*anchor)))
        if not self._await(cond, timeout):
            self.log("error", f"锚点没出现 → 没按键（{note or key}）")
            if dump_tag:
                self._dump_frame(dump_tag)
            return False
        if not self._stable(settle_ms):
            self.log("warn", f"{note or key}：画面仍在变，多等了一下再按")
        for i in range(retry + 1):
            self.press(key, note=note, wait_ms=wait_ms)
            if expect is None:
                ok = self._await_gone(cond, 2.2)
            else:
                exp = expect if callable(expect) else (lambda: bool(self._ocr_here(*expect)))
                ok = self._await(exp, 2.2)
            if ok:
                return True
            if i < retry:
                self.log("warn", f"{note or key}：按了没生效，只重按同一个键一次")
                self._sleep(300)
        self.log("error", f"{note or key}：按键后目标状态没出现 → 停手")
        if dump_tag:
            self._dump_frame(dump_tag)
        return False

    def tap_move(self, direction: str, times: int = 1, gap_ms: int = 220, note: str = "") -> None:
        for _ in range(max(0, int(times))):
            self.press(direction, note=note, wait_ms=gap_ms)

    # ---------- 一趟 ----------
    def _run(self) -> None:
        profile = self.profile or {}
        name = profile.get("name", "?")
        retry_max = int(profile.get("retry", {}).get("max") or 0)
        fails = 0
        self.log("info", f"开始：{name}（{'演练' if self._dry_run else '实跑'}）")
        door_miss = 0
        planned_end = False
        unexpected_reason = ""
        try:
            while self._alive.is_set():
                if self._finish_requested:
                    self.log("info", "【结束停止】当前趟已结算并回到洞口，不再开始下一趟")
                    self._finish_requested = False
                    self._dlg_stop.set()
                    planned_end = True
                    break
                try:
                    ok = self._one_adventure(profile)
                except StopRequested:
                    if self._safety_stop:
                        # 闪光 / 神兽这类“等你处理”的停下：绝不自动重启游戏
                        raise
                    if getattr(self, "_guard_stop", False):
                        # 保护（过载/卡死）停止：只停，不关游戏
                        raise
                    if getattr(self, "_settle_cursor_retry", False):
                        # 多只宝可梦的结算光标无法安全移开：只有完整查闪并确认神兽未闪
                        # 才允许退出重进继续刷。神兽闪/安全锁在更前面已经拦住。
                        self._settle_cursor_retry = False
                        if (self._boss_shiny_hit or self._safety_stop
                                or not getattr(self, "_shiny_check_clear", False)):
                            raise
                        self._shiny_check_clear = False
                        self.log("warn", "【恢复】神兽已确认未闪，只是结算光标无法移动/确认 → 退出游戏、重新进入，继续刷")
                        if self._recover_game(force=True):
                            self.recoveries += 1
                            self.session_recoveries += 1
                            if self.on_stat and not self._dry_run:
                                try:
                                    self.on_stat("recover", profile)
                                except Exception:  # noqa: BLE001
                                    pass
                            self.last_error = ""
                            continue
                        raise
                    if getattr(self, "_take_fail", False):
                        # 普通闪带走失败：按“卡住”处理 —— 关游戏重进后继续刷。
                        # 神兽闪在更前面（_safety_stop）已经拦住，绝不会走到这里。
                        self._take_fail = False
                        if self._auto_recover:
                            self.log("warn", "【恢复】普通闪带走失败 → 退出游戏、重新进入，继续刷")
                            if self._recover_game():
                                self.recoveries += 1
                                self.session_recoveries += 1
                                if self.on_stat and not self._dry_run:
                                    try:
                                        self.on_stat("recover", profile)
                                    except Exception:  # noqa: BLE001
                                        pass
                                self.last_error = ""
                                continue
                        raise
                    if not self._auto_recover or not self._recover_allowed(self.last_error):
                        raise
                    self.log("warn", f"【恢复】卡住：{str(self.last_error)[:40]} … 尝试重启游戏")
                    if not self._recover_game():
                        raise
                    self.recoveries += 1
                    self.session_recoveries += 1
                    if self.on_stat and not self._dry_run:
                        try:
                            self.on_stat("recover", profile)
                        except Exception:  # noqa: BLE001
                            pass
                    self.last_error = ""
                    continue
                if not ok:
                    self._timing_fail()
                    # 开房没建立（启动失败 / 等待中开房进程退出 / 180 秒仍未进房）允许自动
                    # 重开一次；旧房间必须先由 app._ensure_host 清掉，不能拿残留进程接着等。
                    if self._room_failed:
                        self._room_fail_streak += 1
                        if self._room_fail_streak >= OPEN_ROOM_MAX_ATTEMPTS:
                            last = str(self.last_error or "开房未成功")
                            self.last_error = (
                                f"连续 {self._room_fail_streak} 次开房失败，已安全停止，不再继续空转。"
                                f"最后一次原因：{last}"
                            )
                            unexpected_reason = self.last_error
                            self.log("error", self.last_error)
                            break
                        self.log(
                            "warn",
                            f"本趟开房失败（第 {self._room_fail_streak} 次）→ 结束旧房间，"
                            "自动重新开房再试",
                        )
                    # 战斗异常结束但画面已经是「捉到宝可梦了」：先按结算页检查闪光，
                    # 不能直接“不带走”离开，否则列表里的闪会被静默丢掉。
                    if getattr(self, "_early_settle", False) and self._trip_catches:
                        self._early_settle = False
                        self.log("warn", f"战斗失败：出现结算列表（按投球次数本趟捕获 {len(self._trip_catches)} 只）→ 先检查闪光，再按结算流程离开")
                        try:
                            self._stage_settle(profile)
                        except StopRequested:
                            raise
                        except Exception as exc:  # noqa: BLE001
                            self.log("warn", f"异常结算检查失败：{exc}")
                        self.trips += 1
                        self.session_trips += 1
                        self.fails += 1
                        self.session_fails += 1
                        self.last_result = "失败"
                        if self.on_stat and not self._dry_run:
                            try:
                                self.on_stat("fail", profile)
                            except Exception:  # noqa: BLE001
                                pass
                        continue
                    self._early_settle = False
                    # 战斗失败/中途异常：游戏可能还停在失败画面或结算页。
                    # 以前直接开下一趟，于是新一趟在错误画面上按 A（会打开菜单/选走宝可梦）。
                    self.log("info", "上一趟没正常结束 → 先把画面推进到洞口/保存/目标列表")
                    try:
                        if not self._stage_restart(90):
                            self._safety_stop = True
                            self.last_error = ("上一趟失败后收尾没推进到洞口，已停下；"
                                               "不允许下一趟在替换页/结算列表上按 A")
                            self.log("error", self.last_error)
                            raise StopRequested
                    except StopRequested:
                        raise
                    except Exception as exc:  # noqa: BLE001
                        self._safety_stop = True
                        self.last_error = f"上一趟失败后收尾异常：{exc}"
                        self.log("error", self.last_error)
                        raise StopRequested
                self.trips += 1
                self.session_trips += 1
                self.last_result = "成功" if ok else "失败"
                if self.on_stat and not self._dry_run:
                    try:
                        # 同一笔同时记总运行 +1、成功或失败 +1；演练不算。
                        self.on_stat("win" if ok else "fail", profile)
                    except Exception:  # noqa: BLE001
                        pass
                if self._door_missed:
                    door_miss += 1
                else:
                    door_miss = 0
                if door_miss >= 3:
                    self.last_error = "连续 3 次没找到「现在就出发」，已停下"
                    unexpected_reason = self.last_error
                    self.log("error", "连续 3 次没看到「现在就出发」，已停下。"
                                       "请确认游戏正停在极巨大冒险门口，再点开始")
                    break
                if ok:
                    self.wins += 1
                    self.session_wins += 1
                    fails = 0
                else:
                    self.fails += 1
                    self.session_fails += 1
                    fails += 1
                    if profile.get("retry", {}).get("on_fail", True) is False:
                        self.log("warn", "失败后不重开，已停止")
                        unexpected_reason = "失败后按方案设置不重开，已停止"
                        break
                    if retry_max and fails > retry_max:
                        self.log("warn", f"连续失败 {fails} 次，超过上限，已停止")
                        unexpected_reason = f"连续失败 {fails} 次，超过方案上限，已停止"
                        break
                self.log("info", f"第 {self.trips} 趟结束，累计成功 {self.wins} / 失败 {self.fails}")
                self._sleep(1500)
        except StopRequested:
            self.log("info", "已停止")
            if not self._user_stop_requested:
                unexpected_reason = str(self.last_error or "").strip() or "触发停止条件，未自动重开游戏继续"
        except Exception as exc:  # noqa: BLE001 - 线程里必须把异常带回界面
            self.last_error = str(exc)
            unexpected_reason = str(exc) or "状态机异常"
            self.log("error", f"状态机异常：{exc}")
        finally:
            self.trip_ended = self._now()
            self._finish_requested = False
            self.state = "空闲"
            # 兜底提醒：自动化异常/安全/保护停止后，没有在 _run 内成功重开游戏继续才发。
            # 用户主动停止、正常「结束停止」、演练不打扰。是否已有专属通知、是否去重由
            # app 层按当前邮件开关决定，引擎只上报真实最终停机事件（只读状态，不碰游戏）。
            user_stopped = bool(getattr(self, "_user_stop_requested", False))
            if (not planned_end and not user_stopped and not self._dry_run
                    and unexpected_reason):
                try:
                    self._notify("stopped_unrecovered", "", 0.0, bool(self._boss_shiny_hit),
                                 unexpected_reason)
                except Exception:  # noqa: BLE001 - 通知失败绝不影响停止状态
                    pass

    def _one_adventure(self, profile: dict[str, Any]) -> bool:
        """一趟 = ⓪ 进洞 → ① 开房入房 → ② 选租借 → ③④⑤⑥ 三批循环 → ⑦⑧ 神兽与结算"""
        self._door_missed = False
        self._room_failed = False
        self.trip_started = self._now()
        self._timing_reset()
        ui_started = self._active_now()
        self._ui_clock_started_at = ui_started
        self._stage_ui_started_at = ui_started
        if not getattr(self, "_session_ui_started_at", 0.0):
            self._session_ui_started_at = ui_started
        self._reset_ui_progress_at(ui_started)
        self._trip_catches = []
        self._notified = set()
        self._early_settle = False
        self.step_started = self._now()
        self._step_started_active = self._active_now()
        self.progress = 0.0
        self._progress_at = 0.0
        self._tracked_step = 0
        self._tracked_at = self.step_started
        self._prog_group_cache = None
        try:
            flow = settings_mod.load().get("flow") or {}
            self._speed = {"ns2": 0.85, "normal": 1.0, "ns1": 1.3}.get(
                str(flow.get("speed") or "normal"), 1.0)
            self.apply_flow_settings(flow)
        except Exception:  # noqa: BLE001
            self._speed = 1.0
        self.step = 0
        self.log("info", f"—— 第 {self.trips + 1} 趟开始 ——")
        # 「继续刷」只影响第一趟：用掉就清掉，避免失败后每一趟都去等“中间画面”
        resume = str(self._resume or "").strip().lower()
        self._resume = ""
        if resume and self._at_entrance():
            self.log("info", "继续模式：画面在洞口/存档/目标列表 → 按正常流程进洞")
            resume = ""
        if not resume:
            self._ensure_host()      # 中途继续时不重开房（房间还在）
        if resume:
            # 重启后从中间继续：跳过进洞/开房/选租借，按用户选的波次 + 画面识别接上
            self._timing_resume = True
            ui_started = self._active_now()
            self._ui_clock_started_at = ui_started
            self._stage_ui_started_at = ui_started
            if not getattr(self, "_session_ui_started_at", 0.0):
                self._session_ui_started_at = ui_started
            return self._resume_wave(profile, resume)
        if not self._stage_enter_lair():
            self._door_missed = True
            return False
        if not self._stage_open_room():
            self._room_failed = True
            self._door_missed = True
            return False
        # 成功进入房间才清掉开房失败计数；普通战斗失败不会重置它，避免反复开关房无限循环。
        # 首次失败→恢复→新开房成功后清掉上次错误，界面不能一直挂着过期告警。
        if self._room_fail_streak:
            self.log("info", "开房自动重开成功：已进入新房间")
            self.last_error = ""
        self._room_fail_streak = 0
        self._timing_mark("prep.room", "开房/匹配完成")
        self._pick_rental(profile)
        self._timing_mark("prep.rental", "选择租借")
        nodes = profile.get("nodes") or []
        previous = None
        for node in nodes:
            # 事件属于“上一批打完后、这一次选路后”的路上，不能在战斗前处理。
            if not self._stage_node(node, previous):
                return False
            previous = node
        # 第三批打完不用选路，直接走向神兽：这段路上可能遇到上一批设置的事件
        if previous is not None:
            res = str(previous.get("npc_researcher") or "none")
            bag = str((previous.get("npc_bag") or {}).get("mode") or "none")
            ev = self._stage_event(previous, 25, final_next=True)
            if ev:
                pi = int(previous.get("index") or 1)
                self._timing_mark(f"b{pi}.event.{ev}", f"{self._stage_name(pi)}·事件·{ev}")
        return self._stage_final(profile)

    # ---------- ⓪ 结算后 → 研究员对话 → 进洞 → 匹配界面 ----------
    def _match_screen_state(self, waiting: bool = True) -> str:
        """现在是不是停在「极巨大冒险」的匹配相关界面。

        menu    = 选挑战方式（右侧「大家一起挑战！」）
        room    = 已在房间里（右侧「准备就绪！」）
        waiting = 匹配中（下方「正在等待连接…… 请稍等片刻」）
        空串    = 不在这些界面
        """
        # 模板先判（~4ms）：实测 2-1 菜单帧「一起挑战」100 分、2-3 房间帧「准备就绪」100 分，
        # 其余帧都 ≤31 分，阈值 94 区分度很足。OCR 只在模板不中时兜底。
        # 菜单/房间必须有右下那组真实白色按钮作结构门槛；贴图相似或转场
        # 中间帧偶尔会让单个模板分数飙升，绝不能只凭一帧就按 A。
        panel = self._match_panel_white()
        tm = self._hit(("一起挑战", "准备就绪"))[0] if panel else ""
        if tm == "一起挑战":
            return "menu"
        # 「正在等待连接」必须判在「准备就绪」之前：参考图 2-4 是**转场中间态**，
        # 按钮已经显示「准备就绪」但人还没进房，此时按 A 会被转场吃掉。
        # 实测 2-2（匹配中）、2-4（连接进入）都有这句话，2-3（真房间）没有。
        if waiting and self._ocr_here("event_panel",
                                      ("正在等待连接", "请稍等片刻", "等待连接")):
            return "waiting"
        if tm == "准备就绪":
            return "room"
        # 关键词只取「一起挑战」：完整句「大家一起挑战！」的「大家」在 1080p 下
        # 常被 OCR 漏掉（实测只读出「一起挑战！」），短词包含匹配更稳
        hit = self._ocr_here("match_menu", ("一起挑战", "准备就绪")) if panel else ""
        if hit:
            return "menu" if hit == "一起挑战" else "room"
        if waiting:
            # 对话框位置会漂（有时偏右），再扫一遍底部宽区
            if self._ocr_here("waiting_wide", ("正在等待连接", "请稍等片刻", "等待连接")):
                return "waiting"
        return ""

    def _confirm_match_screen(self, waiting: bool = True) -> str:
        """匹配界面至少连续两帧、跨过短缓存后才确认，避免把洞口转场当成菜单。"""
        first = self._match_screen_state(waiting=waiting)
        if not first:
            return ""
        self._sleep(180)
        self._check()
        return first if self._match_screen_state(waiting=waiting) == first else ""

    def _lair_box_white(self) -> bool:
        """洞口右侧那块白面板在不在（目标列表 / 「现在就出发」菜单都画在这）。

        只统计近白像素占比，不做 OCR，几毫秒。参考图实测：对话 0.00、
        出发菜单 0.58、目标列表 0.69~0.73，所以 0.25 足够分干净。
        """
        frame = self._frame()
        if frame is None:
            return False
        fh, fw = frame.shape[:2]
        x, y, w, h = LAIR_BOX
        kx, ky = fw / 1920.0, fh / 1080.0
        roi = frame[int(y * ky):int((y + h) * ky), int(x * kx):int((x + w) * kx)]
        if roi.size == 0:
            return False
        return float((roi.min(axis=2) > 200).mean()) > 0.25

    def _menu_selected(self, bands, x0: int = 1350, x1: int = 1590) -> int | None:
        """看竖向菜单里哪一行是"高亮"（选中行是深底，未选是白底）。

        参考图实测：选中行亮度 ~63~108，未选行 ~200~240。返回 1/2/3，认不出返回 None。
        """
        frame = self._frame()
        if frame is None:
            return None
        fh, fw = frame.shape[:2]
        kx, ky = fw / 1920.0, fh / 1080.0
        means = []
        for (y0, y1) in bands:
            roi = frame[int(y0 * ky):int(y1 * ky), int(x0 * kx):int(x1 * kx)]
            if roi.size == 0:
                return None
            means.append(float(roi.reshape(-1, 3).mean()))
        order = sorted(range(len(means)), key=lambda i: means[i])
        best = order[0]
        if means[best] < 150 and (len(means) == 1 or means[order[1]] - means[best] > 40):
            return best + 1
        return None

    def _match_menu_sel(self) -> int | None:
        """联机菜单：1=大家一起挑战 2=发起单人挑战 3=退出（房间态：1=准备就绪 2=退出）。"""
        return self._menu_selected(((735, 810), (817, 892), (900, 975)))

    def _door_menu_sel(self) -> int | None:
        """洞口菜单：1=现在就要出发 2=我想听讲解 3=还是先算了。"""
        return self._menu_selected(((637, 693), (697, 757), (762, 817)))

    def _match_panel_white(self) -> bool:
        """右下角那三颗白色选项按钮在不在（联机菜单/房间都画在这）。

        只算近白像素占比，几毫秒。用来在**盲按 A 之前**拦住：
        这一页上按 A = 选中当前项，光标要是在「退出」上就直接退出去了。
        """
        frame = self._frame()
        if frame is None:
            return False
        fh, fw = frame.shape[:2]
        x, y, w, h = 1320, 690, 470, 210
        kx, ky = fw / 1920.0, fh / 1080.0
        roi = frame[int(y * ky):int((y + h) * ky), int(x * kx):int((x + w) * kx)]
        if roi.size == 0:
            return False
        ratio = float((roi.min(axis=2) > 205).mean())
        # 参考图实测：联机菜单/房间 0.63~0.68，普通洞口对话 0.08，取 0.30 分得很开
        return ratio > 0.30

    def _confirm_target_selected(self, timeout: float = 0.9) -> bool | None:
        """按完 ↑ 后等画面更新，再确认「不指定」那行到底有没有变黑。"""
        end = self._now() + timeout
        last: bool | None = None
        while self._now() < end:
            last = self._target_row_selected()
            if last is not None:
                return last
            self._sleep(120)
        return last

    def _target_row_selected(self) -> bool | None:
        """目标列表里「不指定」那一行是不是黑底（= 光标正停在它上面）。

        选中态是黑底白字、未选中是白底黑字（参考图实测 ROI 均值 233 vs 72），
        比 OCR 便宜也更直接：只算一次均值，不怕字认不出。
        拿不到画面返回 None，不在这一层卡住。
        """
        frame = self._frame()
        if frame is None:
            return None
        fh, fw = frame.shape[:2]
        x, y, w, h = ROI["target_menu"]
        kx, ky = fw / 1920.0, fh / 1080.0
        roi = frame[int(y * ky):int((y + h) * ky), int(x * kx):int((x + w) * kx)]
        if roi.size == 0:
            return None
        return float(roi.mean()) < 130.0

    def _dialog_watch_loop(self) -> None:
        """底部对话采集（旁路线程）。

        规则：画面静止 400ms + 主循环空闲 200ms 才 OCR 一次；
        和上一条已收集的句子相比，字符相似度 < 0.30（差异 ≥70%）才记录，
        同时记录距上一条的秒数 dt 和距本阶段开始的 dt_stage。
        """
        day_dir = paths.dialog_dir() / time.strftime("%Y-%m-%d")
        last_small = None
        last_change = 0.0
        last_done = None
        stage = ""
        stage_t = self._now()
        while not self._dlg_stop.is_set():
            try:
                time.sleep(0.2)
                if not self._alive.is_set():
                    break
                if not self._dlg_enabled:
                    continue
                frame = self.capture.fresh_frame(max_age=2.0)
                if frame is None:
                    continue
                if self.state != stage:
                    stage, stage_t = self.state, self._now()
                fh, fw = frame.shape[:2]
                kx, ky = fw / 1920.0, fh / 1080.0
                x, y, w, h = ROI["dialog_band"]
                x0, y0 = int(x * kx), int(y * ky)
                band = frame[y0:int((y + h) * ky), x0:int((x + w) * kx)]
                if band.size == 0:
                    continue
                small = band[::8, ::8].astype(np.int16)
                if last_small is None or small.shape != last_small.shape:
                    last_small, last_change = small, self._now()
                    continue
                if float(np.abs(small - last_small).mean()) > 3.0:
                    last_small, last_change = small, self._now()
                    continue
                if self._now() - last_change < 0.4:
                    continue
                if last_done is not None and last_done.shape == small.shape \
                        and float(np.abs(small - last_done).mean()) < 2.0:
                    continue
                if self._now() - self._last_activity < 0.2:
                    continue

                kind, box = dialog_frame(band)
                last_done = small.copy()
                text = ""
                if kind:
                    bx, by, bw, bh = box
                    hh = bh // 2
                    rx0, ry0 = ROI["dialog_band"][0], ROI["dialog_band"][1]
                    lines = []
                    for (ry, rh) in ((by + 10, max(24, hh - 12)),
                                     (by + hh, max(24, bh - hh - 8))):
                        # 换算回 1920×1080 坐标系（OcrReader 内部按参考分辨率缩放）
                        rect = (rx0 + (bx + 16) / kx, ry0 + ry / ky,
                                max(40, bw - 32) / kx, rh / ky)
                        info = self.ocr.probe(frame, rect, (), invert=False)
                        txt = str(info.get("raw") or "").strip()
                        if len(txt) < 2:
                            alt = self.ocr.probe(frame, rect, (), invert=True)
                            alt_txt = str(alt.get("raw") or "").strip()
                            if len(alt_txt) > len(txt):
                                txt = alt_txt
                        if txt:
                            lines.append(txt)
                    text = "\n".join(lines)
                norm = _dlg_norm(text)
                if not norm:
                    self._dialog_mark_end(stage_t)
                    continue
                sim = (SequenceMatcher(None, self._dlg_last_norm, norm).ratio()
                       if self._dlg_last_norm else 0.0)
                if sim >= 0.30:
                    continue
                self._dlg_last_norm = norm
                self._dialog_record(text, str(kind), band, round(sim, 2), stage_t)
            except Exception:  # noqa: BLE001
                time.sleep(0.5)

    def set_dialog_capture(self, screenshot: bool = False, log: bool | None = None) -> None:
        """分别开关对话截图 / JSONL 日志；两个都关时不 OCR、不写任何文件。

        旧调用 set_dialog_capture(on) 保持兼容：只给一个参数时等同于截图和日志一起开/关。
        """
        if log is None:
            log = screenshot
        self._dlg_screenshot = bool(screenshot)
        self._dlg_log = bool(log)
        self._dlg_enabled = bool(self._dlg_screenshot or self._dlg_log)
        if not self._dlg_enabled:
            self.latest_dialog = {}

    def set_boss_judge_shot(self, on: bool) -> None:
        """打开/关闭神兽判定页面截图。只影响调试留存，不参与闪光判定或按键。"""
        self._boss_judge_shot = bool(on)

    def _dialog_dir(self):
        return paths.dialog_dir() / time.strftime("%Y-%m-%d")

    def _dialog_append(self, row: dict[str, Any]) -> None:
        try:
            d = self._dialog_dir()
            d.mkdir(parents=True, exist_ok=True)
            with open(d / "dialog.jsonl", "a", encoding="utf-8") as fh:
                fh.write(json.dumps(row, ensure_ascii=False) + "\n")
        except OSError:
            pass

    def _dialog_record(self, text: str, style: str, band, sim: float, stage_t: float) -> None:
        """真正收一条：按两个独立开关决定存图、写 JSONL，并更新界面显示。"""
        if not (self._dlg_screenshot or self._dlg_log):
            return
        now = self._now()
        dt = (now - self._dlg_last_t) if self._dlg_last_t else 0.0
        self._dlg_last_t = now
        self._dlg_seq += 1
        prof = self.profile or {}
        # 文件名里的文字最多取 40 字（原来 14 字会把长句截断；JSONL 里始终是全文）
        safe = re.sub(r"[^0-9A-Za-z\u4e00-\u9fa5]+", "", text.replace("\n", ""))[:40]
        img = ""
        if self._dlg_screenshot:
            try:
                import cv2
                d = self._dialog_dir()
                d.mkdir(parents=True, exist_ok=True)
                base = f"{time.strftime('%H%M%S')}_{self.trips + 1}_{self._dlg_seq:03d}"
                img = f"{base}_{safe}.jpg" if safe else f"{base}.jpg"
                ok, buf = cv2.imencode(".jpg", band, [int(cv2.IMWRITE_JPEG_QUALITY), 78])
                if ok:
                    (d / img).write_bytes(buf.tobytes())
                else:
                    img = ""
            except Exception:  # noqa: BLE001
                img = ""
        if self._dlg_log:
            self._dialog_append({
                "t": time.strftime("%Y-%m-%d %H:%M:%S"),
                "dt": round(dt, 1),
                "dt_stage": round(now - stage_t, 1),
                "kind": "dialog",
                "trip": self.trips + 1,
                "species": prof.get("species"),
                "seed": prof.get("seed") or "",
                "stage": self.state,
                "style": style,
                "text": text,
                "img": img,
                "sim": sim,
            })
        self.latest_dialog = {"text": text, "style": style, "t": time.strftime("%H:%M:%S"),
                              "dt": round(dt, 1), "stage": self.state, "kind": "dialog"}

    def _dialog_mark_end(self, stage_t: float) -> None:
        """上一条有字、现在没有对话框了：补一条结束标记（不存图），方便切事件区间。"""
        if not self._dlg_last_norm:
            return
        self._dlg_last_norm = ""
        now = self._now()
        dt = (now - self._dlg_last_t) if self._dlg_last_t else 0.0
        self._dlg_last_t = now
        prof = self.profile or {}
        if not self._dlg_log:
            return
        self._dialog_append({
            "t": time.strftime("%Y-%m-%d %H:%M:%S"),
            "dt": round(dt, 1),
            "dt_stage": round(now - stage_t, 1),
            "kind": "end",
            "trip": self.trips + 1,
            "species": prof.get("species"),
            "seed": prof.get("seed") or "",
            "stage": self.state,
            "style": "",
            "text": "",
            "img": "",
            "sim": 1.0,
        })

    def _ensure_host(self) -> None:
        """让 app 层检查/拉起开房程序；失败只记日志，不影响主流程。"""
        if not self.on_host:
            return
        try:
            self.on_host()
        except Exception as exc:  # noqa: BLE001
            self.log("warn", f"检查开房程序失败：{exc}")

    def _stage_enter_lair(self) -> bool:
        """从「研究员面前 / 上一趟结算画面」一路按到匹配界面。

        这一段没有固定键序：研究员对话长短、目标列表里有几只已登记的神兽、
        这一趟要不要存档，都随账号变化，写死 A*N 必断。所以只认两个关键画面：

          · 目标列表：右侧出现宝可梦名字，最后一项是「不指定」
            → 立刻停手，按 ↑ 绕到最下面再 A。**多按一次 A 就会选中最上面那只神兽**，
              开错房、匹配不上，所以识别必须先于按键。
          · 存档询问：「要保存目前为止的冒险记录吗？」+ 是/否（光标默认「是」）
            → 按 A 保存。**不保存进不去游戏**，所以这里必须按，不能跳过。

        其余时间一律按 A 推进对话。看到匹配界面立刻返回，一个键都不多按。
        """
        flow = settings_mod.load().get("flow", {}) or {}
        timeout = float(flow.get("lair_timeout") or 180)
        if self._dry_run:
            # 演练一个键都不发，对话框不会动，等满 180 秒纯属浪费
            timeout = min(timeout, 10.0)
            self.log("warn", "演练不发按键：进洞段只能验证识别，10 秒后放弃。"
                             "真机要过这一段请关掉演练（可以留着逐步调试）")
        self.state = f"{self._stage_name(1)}·进洞"
        self.phase = "洞口准备"
        self.step = 0
        self.log("info", "【⓪ 进洞】A 推进对话 → 目标列表选「不指定」→ 存档 → 匹配界面")
        self.say("进洞：一路按 A 推进对话中…")

        deadline = self._now() + timeout
        presses = 0
        picks = 0
        blind_menu = 0
        blind_menu_start = 0.0
        said_save = False
        tick = 0
        while self._now() < deadline:
            self._check()
            # 游戏其实已经在战斗里（上一趟被中断、没退回洞口）：
            # 进洞模式绝不能在这里按 A（会开指令菜单/选宝可梦），直接停。
            if self._hit(("战斗",))[0] or self._ocr_here("battle_escape", ("逃走",)):
                self.last_error = ("游戏当前在战斗中：请用「继续刷」选大概进度接上；"
                                   "「开始刷」只从洞口开始，不会在战斗里盲按 A")
                self.log("error", self.last_error)
                self._dump_frame("enter_in_battle")
                raise StopRequested
            if self.capture.stale() > 3.0:
                # 没有新帧就别按键：画面停住时这里会一直空按 A
                self._sleep(300)
                continue
            box_white = self._lair_box_white()
            tick += 1
            # 右下白块（匹配按钮）是几毫秒的像素判断：白块在就一定做识别，
            # 白块不在也每 4 轮兜一次，绝不会在匹配界面上漏认后乱按 A。
            panel = self._match_panel_white()
            if panel or tick % 4 == 1:
                screen = self._confirm_match_screen(waiting=False)
                if screen:
                    self.log("info", f"→ 已到「极巨大冒险」匹配界面（{screen}）")
                    self.say("到匹配界面了 → 准备选「大家一起挑战」")
                    return True

            # 白面板一出现，先认「现在就出发」。
            # 它和目标列表互斥地画在同一块面板上，而且 OCR 只要 ~0.6 秒；
            # 原来先认 target_menu（带反色，实测 1.8 秒）再认 door_menu，
            # 等于在洞口每轮白烧 2 秒多——这就是「菜单都出来了还顿好几秒」。
            box = box_white
            door_here = ""
            if box:
                # 洞口菜单位置固定，先用模板匹配：实测 ~10ms，而 OCR 要 0.6 秒。
                # 参考图验证：「现在就出发」在菜单帧 96 分，其它帧 9~34 分，区分度足够。
                door_here = self._hit(("现在就出发",))[0]
                if not door_here:
                    door_here = self._ocr_here("door_menu",
                                               ("现在就出发", "现在就要出发", "出发挑战"))
            if box and door_here:
                sel = self._door_menu_sel()
                if sel and sel > 1:
                    self.log("see", f"洞口菜单高亮在第 {sel} 项 → 上移 {sel - 1} 次再按 A")
                    for _ in range(sel - 1):
                        self.press("UP", note="光标上移", wait_ms=300)
                else:
                    self.log("see", "洞口菜单出现 → 按 A 选「现在就要出发」")
                self._timing_begin()
                self.press("A", note="现在就出发", wait_ms=300)
                continue

            # 目标列表：认「不指定」。它是列表里独有的一项，认到就是列表。
            # auto_invert：选中时是黑底白字，没选中是白底黑字，两种都要认。
            in_list = False
            if box and not door_here:
                in_list = bool(self._ocr_here("target_menu", ("不指定",), auto_invert=True))
                if not in_list:
                    # 第二路信号：「请问您要去找哪个宝可梦呢？」+ 右侧白面板。
                    in_list = bool(self._ocr_here("lair_ask", ("哪个宝可梦", "要去找")))
            if in_list:
                picks += 1
                if picks > 3:
                    self.last_error = "目标列表反复出现（选了 3 次还没进去），已停下"
                    self.log("error", self.last_error)
                    return False
                self.log("see", f"目标列表出现（第 {picks} 次）→ 直接 B 选「不指定」，不按方向键/A")
                self.say("找到目标列表 → 按 B 选「不指定」…")
                self.press("B", note="选不指定（B）", wait_ms=500)
                self.say("已按 B 选「不指定」，等它确认中…")
                continue

            # 白面板但不是目标列表：判断是不是联机菜单（右下三颗白按钮）。
            # 联机菜单上按 A = 选中当前项（光标在「退出」上就直接退出），所以绝不盲按。
            if box and self._match_panel_white():
                screen = self._confirm_match_screen(waiting=True)
                if screen:
                    self.log("info", f"→ 右下出现匹配按钮，已到联机界面（{screen}）")
                    self.say("到联机界面了 → 准备选「大家一起挑战」")
                    return True
                # 白块在但字没读出来：不能再按 A（可能是洞口菜单/目标列表，按错就退出或选错神兽）。
                # 连续 15 帧都读不出就停下并写清原因，比无限空等或乱按都好。
                if not blind_menu:
                    blind_menu_start = self._now()
                blind_menu += 1
                waited = self._now() - blind_menu_start
                # 联机等待画面有时要等主机/对方 1~2 分钟，不能 50 秒就判失败。
                if waited >= 180:
                    self.last_error = "右下菜单连续 180 秒认不出文字（匹配界面/洞口菜单/目标列表），已停下"
                    self.log("error", self.last_error)
                    return False
                if blind_menu % 10 == 1:
                    self.log("warn", f"右下菜单暂时读不出文字（已等 {waited:.0f}s），先等，不乱按")
                self._sleep(400)
                continue
            blind_menu = 0
            blind_menu_start = 0.0

            # 存档询问：光标默认在「是」，直接按 A 就是保存；
            # OCR 只用来写日志，所以不用每轮都做（每 5 轮查一次）
            if tick % 5 == 1 and self._ocr_here("save_ask", ("要保存", "冒险记录")):
                if not said_save:
                    said_save = True
                    self.log("see", "存档询问 → 光标默认「是」，按 A 保存")
                    self.say("保存进度中（按 A 选「是」）…")
                self.press("A", note="保存记录", wait_ms=300)
                continue

            # 兜底巡检：每 20 次 A 看一眼是不是误进了战斗/租借页，误进就别再乱按
            presses += 1
            if presses % 20 == 0:
                if self._ocr_here("rental_title", ("按顺序选择",)):
                    self.last_error = "已经在选租借页，说明这一趟早就进房了；请从研究员面前或匹配界面开始"
                    self.log("error", self.last_error)
                    return False
                if self._ocr_here("battle_escape", ("逃走",)):
                    self.last_error = "进洞途中发现自己在战斗里，已停下，请手动回到研究员面前"
                    self.log("error", self.last_error)
                    return False
            # 按一次，然后「对话换句」或「白面板出现」任一命中就立刻回循环去识别。
            # 原先这里无条件等满 2 秒——菜单早就弹出来了，程序还在傻等。
            self._press_step_probe("A", "推进对话", timeout=1.0,
                                   probe=self._lair_box_white)

        self.log("warn", f"{timeout:.0f} 秒内没走到匹配界面")
        return False

    # ---------- ① 匹配界面 → 进房 ----------
    def _stage_open_room(self) -> bool:
        """起点就是「极巨大冒险」的匹配界面，跑到房间里按下「准备就绪」。

        为什么从这儿开始：大厅里和 NPC 对话那段没有任何稳定可认的元素，
        硬要识别只能盲按，一旦按错就会走到单人模式或指定错目标。
        匹配界面左上角有「极巨大冒险」标题，右下角三个选项，位置固定、文字清楚。

        关键是这三个状态**共用右下同一个位置**（y≈748），所以一个 ROI 加不同
        关键词就能分辨，不需要三套模板：
            匹配界面（2-1）→ 「大家一起挑战！」
            匹配中  （2-2）→ 没有按钮，只有「正在等待连接」
            房间内  （2-3）→ 「准备就绪！」
        """
        self.state = f"{self._stage_name(1)}·匹配界面"
        self.phase = "匹配中"
        self.step = 0
        self._ensure_host()
        self.log("info", "【① 开房】等「极巨大冒险」标题 → 选大家一起挑战 → 按准备就绪")
        self.say("开房：等「极巨大冒险」标题…")

        # 说明：左上角「极巨大冒险」是大字号艺术字，OCR 实测 750~900ms 还认不出（只读到「冒险」），
        # 所以位置确认改用右下角那三个选项——它们只在匹配界面/房间里出现，17~31ms，一认一个准。

        # 状态循环：三种状态都可能出现，无论从哪一步进来都能接住
        # 游戏本身的匹配倒计时约 2 分钟，这里等 180 秒，别在匹配中途放弃
        deadline = self._now() + 180
        t0 = self._now()
        tried_join = 0        # 按过多少次「大家一起挑战」
        stale = 0             # 按了但画面没走的次数
        unknown = 0
        waiting_seen = False
        lan_reset_wait = 0.0  # 游戏重启后，本地局域网一直等不到广播的起点
        menu_since: float | None = None   # 首次看到匹配菜单的时刻（用于静置确认）
        while self._now() < deadline:
            self._check()
            screen = self._match_screen_state()
            if screen != "menu":
                menu_since = None
            if screen != "waiting":
                lan_reset_wait = 0.0
            # 开房进程如果在等待中退出，房间就不会出现。不要把它误报成“开房板异常”：
            # 上游脚本可能只是等控制台 300 秒超时后正常退出（返回码 0）。本趟按开房
            # 失败返回，交给 _run 自动开新房重试一次；不能在这里继续空等，也不能乱按键。
            if screen == "waiting" and self._now() - t0 > 15 and self.host_status:
                try:
                    hs = self.host_status() or {}
                except Exception:  # noqa: BLE001
                    hs = {}
                if hs and not hs.get("running") and not hs.get("ok"):
                    err = str(hs.get("error") or "").strip()
                    if err:
                        why = f"原因：{err}"
                    else:
                        code = hs.get("exit_code")
                        why = ("开房程序正常退出但没有建立房间"
                               + (f"（返回码 {code}，通常是等待控制台加入超时）" if code is not None
                                  else "，没有记录错误"))
                    self.last_error = (
                        f"开房失败：{why}。本趟没有进入房间；程序会结束旧进程并自动重新开房一次。"
                    )
                    self.log("warn", self.last_error)
                    return False
            if screen == "room":
                unknown = 0
                self.log("info", "→ 已在房间内，按 A 准备")
                self.say("进房了 → 按「准备就绪」中…")
                self.press("A", note="准备就绪", wait_ms=200)
                # 「准备就绪！」在还有人「正在搜寻」时是灰的，按了没反应。
                # 所以不能按一下就当成功——要等到真的进了选租借页再交棒。
                # 这里要等的是「按完准备就绪 → 主机交棒 → 租借页出现」，
                # 真机实测交棒本身就要 5 秒左右（07:28:27 按键 → 07:28:32 handover），
                # 收到 3 秒会在转场完成前就超时；虽然后续循环还能补救，
                # 但没必要冒这个险，恢复 10 秒。提速放在「按键前」的轮询上，
                # 而不是压缩游戏自己的加载时间。
                if self._wait_ocr("rental_title", ("按顺序选择",), 10.0, quiet=True):
                    self.log("info", "→ 已进入选租借页")
                    self._game_restarted = False
                    return True
                self.log("see", "按了准备就绪但还没进选租借（按钮可能还是灰的），继续等")
                continue
            if screen == "menu":
                unknown = 0
                if not tried_join:
                    # 进洞最后一下 A 可能恰好把对话推进到菜单，也可能已经选中了
                    # 当前项「大家一起挑战」。不能看到菜单就再按一次 A：先保持静默，
                    # 等上一下按键的转场和采集延迟彻底过去；若已进入等待画面，
                    # 下一次识别会走 waiting 分支，只等待、绝不追加 A。
                    if menu_since is None:
                        menu_since = self._now()
                        self.log("see", "看到「大家一起挑战」菜单 → 先等画面稳定，不抢按 A")
                        self.say("匹配菜单出现，先等上一下按键的画面稳定…")
                        self._sleep(250)
                        continue
                    if self._now() - menu_since < 1.6:
                        self._sleep(200)
                        continue
                # 按过一次后画面还停在这儿，说明那一下没生效（按键丢包 / 还在转场），
                # 隔几轮补按一次，不能一直空等
                if tried_join and stale < 4:
                    stale += 1
                    self._sleep(800)
                    continue
                stale = 0
                tried_join += 1
                sel = self._match_menu_sel()
                if sel and sel > 1:
                    self.log("info", f"→ 菜单高亮在第 {sel} 项 → 上移 {sel - 1} 次回「大家一起挑战」（第 {tried_join} 次）")
                    for _ in range(sel - 1):
                        self.press("UP", note="光标上移", wait_ms=300)
                elif sel == 1:
                    self.log("info", f"→ 高亮已在第 1 项「大家一起挑战」→ 直接 A（第 {tried_join} 次）")
                else:
                    # 识别不到高亮就不按：默认第 1 项只适用于已确认的真实菜单，
                    # 在洞口转场或残影上盲按 A 会把对话推进到奇怪位置。
                    self.log("warn", f"匹配菜单高亮无法确认（第 {tried_join} 次）→ 不按 A，继续等清晰画面")
                    tried_join -= 1
                    self._sleep(500)
                    continue
                self.say("选「大家一起挑战」中…")
                self.press("A", note="大家一起挑战", wait_ms=300)
                waiting_seen = False
                # 防呆：正常会先出现「正在等待连接」或进房；如果没出现这些、
                # 却直接进了选租借，说明被选成了「发起单人挑战」——立刻停下，
                # 不然就白打一整趟单人。
                ok_room = False
                end = self._now() + 5
                while self._now() < end:
                    self._check()
                    if self._match_screen_state() in ("room", "waiting"):
                        ok_room = True
                        break
                    self._sleep(300)
                if not ok_room and self._wait_ocr("rental_title", ("按顺序选择",), 0.3, quiet=True):
                    self.last_error = ("按「大家一起挑战」后直接进了选租借：被选成了单人挑战。"
                                       "已停下，没有开打；请确认联机菜单高亮后再开始")
                    self.log("error", self.last_error)
                    return False
                continue
            if screen == "waiting":
                unknown = 0
                if not waiting_seen:
                    waiting_seen = True
                    self.log("see", "对话框「正在等待连接」→ 匹配等待中，只观察、绝不按 A")
                    self.say("匹配中，等队友…（只观察，不按键）")
                if getattr(self, "_game_restarted", False):
                    if lan_reset_wait <= 0.0:
                        lan_reset_wait = self._now()
                    hs = {}
                    probe = getattr(self, "host_status", None)
                    if probe:
                        try:
                            hs = probe() or {}
                        except Exception:  # noqa: BLE001
                            hs = {}
                    # 只有在真正的本地 LAN 进程中等不到广播才早停；板子开房和已收到
                    # 广播但正常转场的慢画面都保持原来的等待逻辑。
                    if (hs.get("running") and hs.get("process_use_lan")
                            and not hs.get("lan_broadcast_seen")
                            and self._now() - lan_reset_wait >= LAN_REENABLE_STOP_S):
                        self.last_error = (
                            "游戏重启后本地模式会被重置：开房进程等了 "
                            f"{LAN_REENABLE_STOP_S:.0f} 秒仍没收到 Switch 局域网广播，"
                            "已安全停止，不再空等。请先把 Switch 停在游戏内「设置」界面，"
                            "按 L + R + 按下左摇杆；看到本地模式已开启的提示后，"
                            "再回「极巨大冒险」联机界面点开始。"
                        )
                        self.log("error", self.last_error)
                        raise StopRequested
                # 400ms 一轮：匹配画面是静止的，OCR 走缓存几乎不耗时；
                # 原来的 1200ms 会让「准备就绪！」亮起后还要再等一两秒才被发现。
                self._sleep(400)
                continue

            # 选过「大家一起挑战」以后，在认出 waiting/room 之前一律只等。
            # 转场、压缩延迟或短暂误识别绝不能落入下面的洞口/存档兜底分支，
            # 也不能因为“菜单没读清”就重按 A，否则会把刚进的匹配退出。
            if tried_join:
                unknown += 1
                if unknown and unknown % 10 == 1:
                    self.log("warn", "已选「大家一起挑战」→ 等待匹配/房间中，只观察，不按任何键")
                self._sleep(500)
                continue

            # 认不出任何已知状态。这里**绝不盲按 B**：战斗页按 B 会逃跑、
            # 对话里按 B 会取消，乱按比停下更糟。只等待并提示，超时交给上层停。
            # 兜底：万一进洞阶段提前交棒，这里也能把洞口这几页推过去
            if self._ocr_here("door_menu", ("现在就出发", "现在就要出发", "出发挑战")):
                sel = self._door_menu_sel()
                if sel and sel > 1:
                    self.log("see", f"洞口确认高亮在第 {sel} 项 → 上移 {sel - 1} 次再按 A")
                    for _ in range(sel - 1):
                        self.press("UP", note="光标上移", wait_ms=300)
                else:
                    self.log("see", "洞口出发确认 → 按 A 选「现在就要出发」")
                self.say("出发确认中…")
                self._timing_begin()
                self.press("A", note="现在就要出发", wait_ms=300)
                unknown = 0
                continue
            if self._ocr_here("save_ask", ("要保存", "冒险记录")):
                self.log("see", "存档询问 → 按 A 保存")
                self.press("A", note="保存记录", wait_ms=1300)
                unknown = 0
                continue
            if self._ocr_here("target_menu", ("不指定",), auto_invert=True) or \
                    self._ocr_here("lair_ask", ("哪个宝可梦", "要去找")):
                self.log("see", "目标列表 → 直接 B 选「不指定」，不按方向键/A")
                self.say("选「不指定」中…")
                self.press("B", note="选不指定（B）", wait_ms=500)
                unknown = 0
                continue

            unknown += 1
            if unknown and unknown % 10 == 1:
                self.log("warn", f"当前界面既不是匹配界面也不是房间（第 {unknown} 次），继续等（不会乱按键）")
            self._sleep(700)

        if waiting_seen:
            self.last_error = (
                "开房超时：等待控制台加入房间超过 180 秒，房间没有建立。"
                "这不是没认出菜单；程序会结束旧开房进程并重新开房一次。"
            )
        elif tried_join:
            self.last_error = (
                "开房超时：按了「大家一起挑战」后 180 秒内仍未进入房间或选租借页。"
                "程序会重新开房一次；若反复出现请检查开房板和游戏本地联机状态。"
            )
        else:
            self.last_error = (
                "开房超时：180 秒内没认出任何匹配界面/房间选项。"
                "请把游戏停在「极巨大冒险」的匹配界面（右下角有「大家一起挑战！」）再开始。"
            )
        self.log("error", self.last_error)
        return False

    def _pick_rental(self, profile: dict[str, Any]) -> None:
        """选租借宝可梦。

        4 人房间 = 1 个板子（pokeldn 固件建的虚拟角色，负责开房，固定第一个选，
        但不归本程序操作）+ 1 个本程序操作的真人号（settings.ocr.my_name）+ 2 个 NPC。

        所以流程是：板子先选 → 轮到本程序（判「<昵称>选择中」）→ 两个 NPC 选。
        本程序选完必须完全静默，等这一页整体消失，否则会顶掉别人的选择。
        旧实现在页面刚出来就盲按 A，那时候还没轮到，按键会被丢掉。
        """
        self.state = f"{self._stage_name(1)}·选租借"
        self.phase = "选租借"
        self.step = 0
        rental = max(1, min(3, int(profile.get("rental") or 1)))
        self.log("info", f"【② 选租借】等「按顺序选择」→ 等横幅「{self.my_name or '我的昵称'}选择中」→ 选第 {rental} 只")
        self.say(f"选租借宝可梦：准备选第 {rental} 只…")

        if not self.ocr.available:
            self.log("error", f"OCR 不可用，无法判断选租借界面：{self.ocr.error}")
            return

        # 1) 等选租借页出现。这一步一个键都不按
        if not self._wait_ocr("rental_title", ("按顺序选择",), RENTAL_PAGE_TIMEOUT):
            self.log("warn", f"{RENTAL_PAGE_TIMEOUT:.0f} 秒内没看到「按顺序选择」，跳过选租借")
            return
        self.log("info", "已在选租借页，等轮到自己")

        # 2) 等轮到自己：右上角横幅「<昵称>选择中」
        mine = False
        t0 = self._now()
        banner = ""
        while self._now() - t0 < RENTAL_TURN_TIMEOUT:
            self._check()
            banner = self._ocr_text("rental_banner")
            picking = bool(banner) and self.ocr.match(banner, "选择中")
            if picking and self.my_name and self.my_name in banner:
                mine = True
                self.log("info", f"→ 轮到自己（横幅「{banner}」），准备选第 {rental} 只")
                break
            if not picking and self._now() - t0 > RENTAL_TURN_GUESS:
                mine = True
                self.log("warn", f"横幅读不到轮次（当前「{banner or '空白'}」），按房主顺序直接选")
                break
            time.sleep(0.25)
        if not mine:
            self.log("warn", "一直没等到自己的轮次，仍按设置尝试选择")

        # 3) 选第 n 只：光标初始在第 1 只，往下移 rental-1 次
        self._sleep(300)
        if rental > 1:
            self.tap_move("DOWN", rental - 1, note=f"移到第 {rental} 只")
        self.press("A", note=f"选第 {rental} 只租借", wait_ms=900)
        self.say(f"选第 {rental} 只租借中…")

        # 4) 确认选中：横幅不再显示自己，说明已经交给下一个人
        self._sleep(800)
        done = False
        banner = ""
        for _ in range(4):
            self._check()
            banner = self._ocr_text("rental_banner")
            if not banner or (self.my_name and self.my_name not in banner):
                done = True
                break
            time.sleep(0.5)
        if done:
            self.log("info", "选租借完成，交给下一位")
        else:
            self.log("warn", f"选完横幅仍是「{banner}」，补按一次 A")
            self.press("A", note="补确认", wait_ms=900)

        # 5) 等真人 + 两个 NPC 选完，整页消失。这段全程静默，一个键都不能碰
        self.state = f"{self._stage_name(1)}·等队友选宝可梦"
        t0 = self._now()
        miss = 0
        while self._now() - t0 < RENTAL_DONE_TIMEOUT:
            self._check()
            if self._ocr_here("rental_title", ("按顺序选择",)):
                miss = 0
            else:
                miss += 1
                if miss >= 2:  # 连续两次读不到才算走完，防单帧误判
                    self.log("info", f"四人都选完（等了 {self._now() - t0:.0f} 秒），进入冒险")
                    return
            time.sleep(1.0)
        self.log("warn", f"等队友超过 {RENTAL_DONE_TIMEOUT:.0f} 秒，选租借页仍未消失")

    # ---------- ③ ~ ⑥ 一批的完整流程 ----------
    def _at_entrance(self) -> bool:
        """是不是正停在洞口/存档/目标列表（这种画面直接按正常流程进洞即可）。"""
        try:
            if self._hit(("现在就出发",))[0]:
                return True
            if self._ocr_here("door_menu", ("现在就出发", "现在就要出发", "出发挑战")):
                return True
            if self._ocr_here("save_ask", ("要保存", "冒险记录")):
                return True
            if self._ocr_here("target_menu", ("不指定",), auto_invert=True):
                return True
            if self._ocr_here("lair_ask", ("哪个宝可梦", "要去找")):
                return True
        except StopRequested:
            raise
        except Exception:  # noqa: BLE001
            pass
        return False

    def _scene_now(self) -> str:
        """认当前画面属于哪一段：settle / route / capture / battle / ""。"""
        try:
            if self._settle_list_here() or self._ocr_here(
                    "settle_title", ("捉到宝可梦", "选1只", "带回去的宝可梦")):
                return "settle"
            if self._ocr_here("swap_opt", ("替换同行", "维持现状", "继续前进")):
                return "swap"
            if self._ocr_here("route_prompt", ("要走哪条路", "哪条路")):
                return "route"
            if self._hit(("是否捕捉", "捕捉"))[0]:
                return "capture"
            if self._hit(("战斗",))[0] or self._ocr_here("battle_escape", ("逃走",)):
                return "battle"
        except StopRequested:
            raise
        except Exception:  # noqa: BLE001
            pass
        return ""

    def _resume_wave(self, profile: dict[str, Any], wave: str = "") -> bool:
        """继续模式：用户选波次（1/2/3/final），程序识别当前画面后接着跑。"""
        wave = str(wave or "").strip().lower()
        final = wave in ("final", "4", "boss", "最终段", "最终战")
        idx = 4 if final else (int(wave) if wave.isdigit() and 1 <= int(wave) <= 3 else 1)
        nodes = profile.get("nodes") or []
        node = dict(nodes[idx - 1]) if (0 < idx <= len(nodes)) else {}
        node["index"] = idx
        self.state = f"{self._stage_name(idx, final)}·继续等待画面"
        self.say(f"继续模式：第 {idx} 波，等待认出当前画面…")
        self.log("info", f"【继续】从第 {idx} 波接上：先识别当前画面（选路/战斗/捕捉/结算）")
        scene = ""
        end = self._now() + 90
        while self._now() < end:
            self._check()
            scene = self._scene_now()
            if scene:
                break
            self._sleep(350)
        if not scene:
            self.last_error = ("继续模式：90 秒内没认出当前画面（选路/战斗/捕捉/结算），已停下。"
                               "请把游戏停在这些页面之一，再选对应波次")
            self.log("error", self.last_error)
            return False
        self.log("info", f"【继续】当前画面={scene}")
        # 替换界面：按 B = 不换（安全），按完再重新识别一次
        for _ in range(2):
            if scene != "swap":
                break
            self.log("warn", "继续：当前在替换界面 → 按 B 选「不换」，再重新识别")
            self.press("B", note="不换（继续模式）", wait_ms=1000)
            self._sleep(700)
            scene = ""
            end = self._now() + 20
            while self._now() < end:
                self._check()
                scene = self._scene_now()
                if scene and scene != "swap":
                    break
                self._sleep(300)
        if scene == "swap":
            self.last_error = ("继续模式：一直停在替换界面，按 B 也没过去；"
                               "为免误换/误带走，已停下，请手动选「不换」后再继续")
            self.log("error", self.last_error)
            return False
        if scene == "settle":
            if not self._stage_settle(profile):
                return False
            self._stage_restart(90)
            return True
        # 接上之后**完全走正常阶段**，不再有“继续模式”的特殊流程
        if final:
            if scene == "route":
                self.last_error = "继续模式：选的是「最终段」，但画面在选路页 → 请改选当前阶段"
                self.log("error", self.last_error)
                return False
            if scene == "battle":
                return self._stage_final(profile)          # 正常：最终战 → 捕捉 → 结算
            self._stage_capture(node, True)                # 已在捕捉页
            return self._stage_settle(profile)

        previous = nodes[idx - 2] if idx >= 2 else None
        if scene == "route":
            if not self._stage_node(node, previous):        # 选路 → 上一批事件 → 战斗 → 捕捉
                return False
        elif scene == "battle":
            if not self._stage_battle(node, idx, False):
                return False
            self._stage_capture(node, False)
        elif scene == "capture":
            self._stage_capture(node, False)
        # 之后就是正常的一趟：剩下的波次 + 最终战 + 结算
        previous = node
        for nxt in nodes[idx:]:
            if not self._stage_node(nxt, previous):
                return False
            previous = nxt
        if previous is not None and str(previous.get("index") or "") != "4":
            res = str(previous.get("npc_researcher") or "none")
            bag = str((previous.get("npc_bag") or {}).get("mode") or "none")
            self._stage_event(previous, 25, final_next=True)
        return self._stage_final(profile)

    def _stage_node(self, node: dict[str, Any], previous: dict[str, Any] | None = None) -> bool:
        index = int(node.get("index") or 1)
        self._move_sig = None        # 新路线：第一场战斗需要重新导航到目标招式
        self.state = self._stage_name(index)
        if not self._stage_route(node, previous):
            return False
        route = int(node.get("route") or 1)
        self._timing_mark(f"b{index}.route.{route}", f"{self._stage_name(index)}·选路")
        # 用户实测：事件不在本批战斗前，而是在上一批打完后、本次选路后。
        # 第 1 批最初选路不会遇到事件，所以 previous 为空时直接开打。
        if previous is not None:
            res = str(previous.get("npc_researcher") or "none")
            bag = str((previous.get("npc_bag") or {}).get("mode") or "none")
            ev = self._stage_event(previous, 25, followup_at=getattr(self, "_route_followup_at", None),
                                   battle_index=index)
            if ev:
                pi = int(previous.get("index") or 1)
                self._timing_mark(f"b{pi}.event.{ev}", f"{self._stage_name(pi)}·事件·{ev}")
        if not self._stage_battle(node, index, False):
            return False
        self._stage_capture(node, False)
        self._timing_mark(f"b{index}.capture", f"{self._stage_name(index)}·捕捉")
        return True

    def _stage_route(self, node: dict[str, Any], previous: dict[str, Any] | None = None) -> bool:
        """③ 选路：等「要走哪条路线」，按方案投票。

        这里**不能**乱按键：选路页上 A 就是"投票"，B 是返回。
        只有确认是「请继续加油啊！」这种对话时才按 A 推进。
        """
        self.state = f"{self._stage_name(int(node.get('index') or 1))}·选路"
        self.phase = "分岔选路"
        self.step = int(node.get("index") or 1)
        route = int(node.get("route") or 1)
        self.log("info", f"【③ 选路】等「要走哪条路」，目标第 {route} 条，最长 90s")
        self.say(f"选路：目标第 {route} 条")
        hit = ""
        deadline = self._now() + 90
        wide_at = self._now() + 8
        while self._now() < deadline:
            self._check()
            hit = self._ocr_here("route_prompt", ("要走哪条路", "哪条路"))
            if hit:
                break
            # 对话推进：只认"加油/再接再厉"这类文字，别的一律不动
            if self._ocr_here("event_panel", ("继续加油", "再接再厉", "加油")):
                self.press("A", note="推进对话", wait_ms=900)
                continue
            if self._now() >= wide_at:
                wide_at = self._now() + 6
                if self._ocr_here("route_prompt_wide", ("要走哪条路", "哪条路")):
                    hit = "wide"
                    break
            self._sleep(200)
        if not hit:
            self.last_error = "没认出「要走哪条路线」，为了不选错路，这一趟先停下"
            self.log("error", self.last_error)
            self.log("warn", "排查：①画面是否被挡住/黑屏；②工具里「存一张图」看看选路页；"
                             "③停在这里后手动选路，或点「开始刷」重试")
            return False
        self.log("see", f"命中「要走哪条路」→ 投票第 {route} 条")
        self._sleep(100)
        if route > 1:
            self.tap_move("RIGHT", route - 1, note=f"选第 {route} 条路")
        else:
            self.log("info", "光标默认在第 1 条，不按方向键")
        self.press("A", note=f"投票第 {route} 条路", wait_ms=300)
        self.detail = "已投票，准备战斗…"
        confirmed_at = self._now()
        self._route_followup_at = confirmed_at + 3.0
        # 投票后：先等确认句（「和大家一起商量后…决定要走这条路」），
        # 没有确认句就等提示消失；都最多等 6 秒
        end = confirmed_at + 6
        while self._now() < end:
            txt = self._dialog_text()
            # 只是提前预告，不改确认句/路线页的任何按键或等待：
            # 有 NPC 计划就显示对应操作；看见树果显示树果；否则 3 秒后直接预告等待战斗选招。
            if self._now() >= self._route_followup_at:
                self.state = self._route_followup_state(previous, txt, next_index=int(node.get("index") or 1))
            if "决定要走" in txt or "商量" in txt:
                self.log("see", f"投票确认句：{txt[:24]}")
                break
            if not self._ocr_here("route_prompt", ("要走哪条路", "哪条路")):
                break
            self._sleep(250)
        return True

    def _stage_final(self, profile: dict[str, Any]) -> bool:
        self.state = "最终段"
        self.phase = "战斗中"
        self.step = 4
        self._move_sig = None
        node = dict(profile.get("final") or {})
        node["index"] = 4
        node["capture"] = node.get("capture", "ball")
        self.log("info", "进入最终段")
        if not self._stage_battle(node, 4, True):
            return False
        self._stage_capture(node, True)
        self._timing_mark("final.capture", "最终段·捕捉")
        return self._stage_settle(profile)

    # ---------- ⑥ 战斗后事件 ----------
    @staticmethod
    def _planned_npc_state(node: dict[str, Any], only: str = "") -> str:
        """按方案生成路上 NPC 的操作提示；only 限定只描述某一类实际遇到的事件。"""
        if not isinstance(node, dict):
            return ""
        res = str(node.get("npc_researcher") or "none").lower()
        bag = str((node.get("npc_bag") or {}).get("mode") or "none").lower()
        parts: list[str] = []
        if only in ("", "研究员"):
            if res == "swap":
                parts.append("研究员换宝可梦")
            elif res not in ("", "none"):
                parts.append("研究员不换")
        if only in ("", "背包客"):
            if bag == "pick":
                parts.append("背包客按清单选道具")
            elif bag not in ("", "none"):
                parts.append("背包客空手离开")
        if not parts:
            return ""
        if len(parts) == 1:
            return "路上事件-" + parts[0]
        short_res = "研究员换人" if res == "swap" else "研究员不换"
        short_bag = "背包客选道具" if bag == "pick" else "背包客空手"
        return f"路上事件-{short_res}/{short_bag}"

    @staticmethod
    def _stage_name(index: int = 1, final: bool = False) -> str:
        """运行提示统一前缀：阶段1 / 阶段2 / 阶段3 / 最终段。"""
        return "最终段" if final else f"阶段{max(1, int(index or 1))}"

    def _current_stage_name(self) -> str:
        m = re.match(r"^(阶段\s*\d+|最终段)", str(self.state or ""))
        if m:
            return m.group(1).replace(" ", "")
        step = int(getattr(self, "step", 0) or 0)
        return self._stage_name(step, step >= 4) if step >= 1 else self._stage_name(1)

    def _battle_wait_state(self, final: bool = False, index: int = 0) -> str:
        return f"{self._stage_name(index, final)}·等待选择技能"

    def _route_followup_state(self, previous: dict[str, Any] | None,
                              observed: str = "", final_next: bool = False,
                              next_index: int = 0) -> str:
        """选路确认后的预期提示：实际看见树果优先，其次方案 NPC，最后先报等待战斗。"""
        txt = str(observed or "")
        prefix = self._stage_name(next_index, final_next)
        if "树果" in txt or "体力得到了回复" in txt:
            return f"{prefix}·路上事件-树果自动回复"
        planned = self._planned_npc_state(previous or {})
        return f"{prefix}·{planned}" if planned else self._battle_wait_state(final_next, next_index)

    def _stage_event(self, node: dict[str, Any], timeout: float = 25.0,
                     followup_at: float | None = None, final_next: bool = False,
                     battle_index: int = 0) -> str:
        """这批打完后路上的事件。树果不用管，研究员/背包客按本批设置处理。

        事件是"可能遇到、也可能什么都没遇到"，所以一边等事件词一边盯选路提示：
        出现选路就说明这段没有事件，直接交回主循环。

        新增提示只改 state：方案有 NPC 时直接说明下一步操作；没有 NPC 且没见树果时，
        选路确认 3 秒后先把提示更新为等待战斗选招，实际遇到事件仍以真实识别为准。
        """
        b = node.get("npc_bag") or {}
        npc_researcher = str(node.get("npc_researcher") or "none").lower()
        npc_bag = str(b.get("mode") or "none").lower()
        planned_label = self._planned_npc_state(node)
        stage_prefix = self._stage_name(battle_index, final_next)
        # state 仅用于界面显示，不参与按键判断，也不改变任何等待时长。
        if planned_label:
            self.state = f"{stage_prefix}·{planned_label}"
        elif followup_at is None:
            # 非选路后的路上（如阶段3捕获后走向神兽）：先显示赶路，3 秒后预告最终段。
            self.state = f"{stage_prefix}·继续前进"
            followup_at = self._now() + 3.0
        # 选路后的情况保持“选路”到 3 秒节点；到点后由循环统一更新，避免提前变动。
        self.phase = "事件"
        self.step = int(node.get("index") or 1)
        self.log("info",
                 f"【⑥ 事件】研究员={npc_researcher}"
                 f" / 背包客={npc_bag}"
                 f" / 树果=系统自动，最长等 {timeout:.0f}s（看到战斗画面就开打）")
        deadline = self._now() + timeout
        if followup_at is None:
            followup_at = self._now() + 3.0
        followup_at = float(followup_at)
        hit = ""
        # 事件、提问、选路都出现在同一块对话框正文里，一次识别就能分辨，
        # 不必每轮分别查三块 ROI（那样一轮要 3 次 OCR，事件检测会明显滞后）
        panel_kw = ("遇到了研究员", "遇到了背包客", "有树果掉在地上",
                    "交换成", "你希望交换", "要走哪条路")
        while self._now() < deadline:
            self._check()
            if not planned_label and self._now() >= followup_at:
                self.state = self._battle_wait_state(final_next, battle_index)
            if self._ocr_here("route_prompt", ("要走哪条路", "哪条路")):
                self.log("see", "还在路线图上（提示未消失）→ 退回选路阶段，不按键")
                return ""
            hit = self._ocr_here("event_panel", panel_kw)
            if hit in ("遇到了研究员", "交换成", "你希望交换"):
                self.log("see", f"对话区命中「{hit}」→ 判为研究员事件")
                hit = "研究员"
                break
            if hit == "遇到了背包客":
                self.log("see", f"对话区命中「{hit}」→ 判为背包客事件")
                hit = "背包客"
                break
            if hit == "有树果掉在地上":
                self.log("see", f"对话区命中「{hit}」→ 判为树果事件")
                hit = "树果"
                break
            if hit == "要走哪条路":
                self.log("see", "对话区命中「要走哪条路」→ 这段没遇到事件，直接到选路")
                return ""
            # 已经进战斗页了：这段路上没有事件，交给战斗阶段
            if not hit and self._hit(("战斗", "捕捉", "助威"))[0]:
                self.log("see", "已经出现战斗指令栏 → 这段没有事件，直接开打")
                return ""
            # 背包客页的标题在左上角，不在对话区
            if self._ocr_here("bag_title", ("携带一个道具", "你可以让宝可梦")):
                self.log("see", "左上标题命中「携带一个道具」→ 判为背包客事件")
                hit = "背包客"
                break
            # 对话框没读出字时不要再瞎按 A：选路页上 A 就是"投票"，
            # 在这块 ROI 偏掉的时候一直按 A 会把路线投成第 1 条。
            # 道具列表可能已经出现，但背包客标题还没读出来；此时绝不能按 A。
            # 必须在「对话框有字就按 A」之前判断，否则残句会选中第一个道具。
            if self._bag_list_here():
                self.log("see", "检测到背包客道具列表 → 判为背包客事件，不再按 A 推进")
                hit = "背包客"
                break
            empty = (self._last_see.get("event_panel") or {}).get("text") or ""
            if empty.strip():
                self.press("A", note="前进", wait_ms=600)
            else:
                self._sleep(300)
        if not hit:
            self.log("warn", "这段时间没看到事件，直接进战斗")
            return ""

        # 实际遇到事件以真实识别为准；已设置的 NPC 保留对应操作，树果显示自动回复。
        if hit == "树果":
            self.state = f"{stage_prefix}·路上事件-树果自动回复"
        else:
            self.state = f"{stage_prefix}·" + (self._planned_npc_state(node, only=hit) or f"路上事件-{hit}")
        self.log("info", f"→ 按{self._stage_name(int(node.get('index') or 1))}的设置处理「{hit}」")
        if "研究员" in hit:
            self._event_researcher(node)
        elif "背包客" in hit:
            self._event_bag(node)
        else:
            self._event_berry()
        return hit

    def _event_researcher(self, node: dict[str, Any]) -> None:
        """研究员：问要不要把同行宝可梦换成别的租用宝可梦。

        **光标默认停在「是」**，所以"不换"必须显式按 ↓ 再 A。
        按完要确认这一页真的过去了：按键被吞（蓝牙/串口抖一下）时，
        界面会停在「是」上，必须重试，否则下一步就会在错误画面上乱走。
        """
        want = str(node.get("npc_researcher") or "keep") == "swap"
        self.log("info", f"研究员：{'换' if want else '不换'}")
        # 等提示出现；这页光标默认在「是」，等的时候绝对不能按 A
        if not self._wait_text("researcher_ask", ("交换成", "你希望交换"), 15):
            self.log("warn", "没等到研究员的选择提示，不动按键")
            return
        self._sleep(2000)         # NPC 对话框弹出后多等 2 秒：动画没结束时的按键会被吃掉

        # 用户实测：研究员这里「不换」按 B 直接取消，不需要 ↓/摇杆。
        for attempt in range(2):
            if want:
                self.press("A", note="选是（换）", wait_ms=1200)
                self.say("换宝可梦：选「是」中…")
            else:
                self.press("B", note="选否（不换，B 取消）", wait_ms=1200)
                self.say("研究员：不换，继续…")
            gone = False
            end = self._now() + 3.0
            while self._now() < end:
                if not self._ocr_here("researcher_ask", ("交换成", "你希望交换")):
                    gone = True
                    break
                self._sleep(250)
            if gone:
                break
            self.log("warn", f"研究员选择页还在（第 {attempt + 1} 次没生效）→ 再按一次相同的键")
            self._sleep(400)
        else:
            self.last_error = "研究员交换页没过去，已停下"
            self.log("error", self.last_error)
            raise StopRequested

        # 答完等这一页过去，避免同一句被反复识别
        end = self._now() + 5
        while self._now() < end:
            if not self._ocr_here("researcher_ask", ("交换成", "你希望交换")):
                break
            self._sleep(300)

    def _bag_list_here(self) -> bool:
        """背包客道具列表是否已经出现。

        标题 OCR 偶尔慢半拍，不能只靠它；右侧大面积蓝色道具面板可作为
        第二判据。这里只读，不发按键。
        """
        if self._ocr_here("bag_title", ("携带一个道具", "你可以让宝可梦")):
            return True
        frame = self._frame()
        if frame is None:
            return False
        fh, fw = frame.shape[:2]
        roi = frame[int(0.10 * fh):int(0.92 * fh), int(0.40 * fw):int(0.98 * fw)]
        if roi.size == 0:
            return False
        b = roi[:, :, 0].astype(np.int16)
        g = roi[:, :, 1].astype(np.int16)
        r = roi[:, :, 2].astype(np.int16)
        blue = (b > 120) & (b > r * 1.25) & (b > g * 1.05)
        return float(blue.mean()) > 0.35

    def _event_bag(self, node: dict[str, Any]) -> None:
        """背包客：5 个携带道具挑 1 个；不反应/空手只按 B，绝不按 A。"""
        bag = node.get("npc_bag") or {}
        mode = str(bag.get("mode") or "skip")
        found = False
        # 先等道具列表出现。列表已经出现时禁止按 A 推进对话，
        # 否则 A 会直接选中当前道具。
        for _ in range(12):
            self._check()
            if self._bag_list_here():
                found = True
                break
            if self._ocr_here("event_panel", ("遇到了背包客", "背包客")) and not self._bag_list_here():
                self.press("A", note="推进背包客对话", wait_ms=600)
            else:
                self._sleep(350)
        if not found:
            self.log("warn", "没等到背包客道具列表（没有按 A，避免误选道具）")
            return
        if mode != "pick":
            self.log("info", "背包客：不反应/空手 → 直接 B 退出，不按 A")
            self.press("B", note="B 退出背包客", wait_ms=800)
            end = self._now() + 3.0
            while self._now() < end:
                self._check()
                if not self._bag_list_here():
                    self.log("see", "背包客道具列表已消失")
                    return
                self._sleep(250)
            self.log("warn", "B 后背包客列表还在 → 再按一次 B")
            self.press("B", note="B 退出背包客（重试）", wait_ms=800)
            end = self._now() + 2.0
            while self._now() < end:
                self._check()
                if not self._bag_list_here():
                    self.log("see", "背包客道具列表已消失")
                    return
                self._sleep(250)
            self.last_error = "背包客列表没退出，已停下（避免按 A 选中道具）"
            self.log("error", self.last_error)
            raise StopRequested
        # pick 模式沿用原逻辑：只有确认列表存在后才读道具名。

        frame = self._frame()
        names = [self.ocr.match_item(self.ocr.text(frame, rect)) for rect in ITEM_SLOTS] if frame is not None else []
        shown = " / ".join(f"{i}.{n or '读不出'}" for i, n in enumerate(names, 1))
        self.log("see", f"背包客 5 个格子：{shown}")
        priority = [str(x) for x in (bag.get("priority") or [])]
        ban = {str(x) for x in (bag.get("ban") or [])}
        pick, pick_name = -1, ""
        for want in priority:
            if want in ban:
                continue
            if want in names:
                pick, pick_name = names.index(want), want
                break
        if pick < 0:
            self.log("see", f"优先清单 {len(priority)} 项在这 5 个里都没出现 → B 空手走")
            self.log("info", "清单里的一个都没有，B 退出")
            self.press("B", note="B 退出", wait_ms=1500)
            return
        self.log("info", f"选第 {pick + 1} 个：{pick_name}")
        if pick > 0:
            self.tap_move("DOWN", pick, note="移到目标道具")
        self.press("A", note=f"拿 {pick_name}", wait_ms=1800)
        if not self._ocr_gone("bag_title", ("携带一个道具", "你可以让宝可梦"), 3.0):
            self.log("warn", "拿了道具但界面还在，再按一次 A")
            self.press("A", note="确认拿取", wait_ms=1500)
            if not self._ocr_gone("bag_title", ("携带一个道具", "你可以让宝可梦"), 3.0):
                self.last_error = "背包客拿取没生效，已停下"
                self.log("error", self.last_error)
                raise StopRequested

    def _event_berry(self) -> None:
        """树果由游戏自己判断吃不吃，玩家无法干预，这里只把对话按过去。"""
        self.log("info", "树果：系统自己处理，只按 A 推进")
        for _ in range(6):
            self._check()
            self.press("A", note="推进树果对话", wait_ms=1000)
            if not self._ocr_here("event_line", ("树果", "体力得到了回复")):
                break

    def _stage_battle(self, node: dict[str, Any], index: int, final: bool) -> bool:
        """④ 对战。只打到「是否捕捉」出现为止，捕捉与换人交给 ⑤。"""
        label = self._stage_name(index, final)
        # 从等待指令栏到下一轮选招前，直接告诉玩家在等选技能；打开菜单后由 _turn 改成选招。
        self.state = self._battle_wait_state(final, int(index or 0))
        self.phase = "战斗中"
        self.step = 4 if final else index
        self.log("info", f"【④ 对战】{label}：认指令栏「战斗/助威/是否捕捉/冒险失败」")
        key = "final" if final else f"b{index}"
        self._timing_mark(f"{key}.battle", f"{label}·开始战斗")
        self._timing_turn = 0
        self._dynamaxed = False      # 每场只能极巨一次
        # 每场战斗开始时游戏都会把招式光标重置到第 1 招（掉线重连后也会重置），
        # 所以"已经选过第 N 招"的标记必须每场清空，第一回合重新导航一次。
        self._move_sig = None
        deadline = self._now() + 300
        miss = 0                 # 模板连续不命中的次数，够了才动 OCR（OCR 一次几百毫秒）
        ocr_backoff = 0.0        # OCR 兜底冷却，避免每轮都跑
        last_key, same = "", 0   # 同一画面连续出现多少次（卡死检测）
        blind = 0                # 连续多少次没认到任何战斗界面
        watch = 0                # 结算列表兜底巡检计数
        dialog_at = 0.0          # 下一次允许按 A 推进对话的时间
        while self._now() < deadline:
            self._check()
            # 一只都没捕获就被击败/战胜：游戏会直接进「获得了报酬」页，
            # 不会出现捕捉提示。以前这里会空等 300 秒，必须在战斗循环里
            # 第一时间识别并退出。
            if self._ocr_here("reward_title", ("获得了报酬", "极矿石")) or \
                    self._ocr_here("reward_next", ("下一步",)):
                self.log("warn", f"{label}：直接到报酬页（本趟没有捕获/战斗结束）→ 结束本趟，不再等指令栏")
                return False
            # 战斗还没结束就直接出现「捉到宝可梦了」结算列表：
            # 说明这趟已经异常结束（没经过捕捉），按战斗失败立刻返回，
            # 不再空等 300 秒（用户实测会白等 5 分钟）。
            watch += 1
            if self._hit(("捉到",))[0] or (
                    watch % 8 == 0 and self._ocr_here(
                        "settle_title", ("捉到宝可梦", "选1只", "带回去的宝可梦"))):
                self.last_error = (f"{label}战斗失败：出现「捉到宝可梦了」结算列表（未经过捕捉）"
                                   "→ 按战斗失败结算，继续处理")
                self.log("warn", self.last_error)
                self._early_settle = True
                self._dump_frame(f"{label}_settle_unexpected")
                return False
            # 阶段白名单：战斗里只认这 6 个，别的阶段命中也当没看见
            key, score = self._hit(("战斗", "捕捉", "是否捕捉", "助威", "冒险失败", "失去了踪影"))
            if not key:
                self.detail = "等待指令栏（战斗 / 助威 / 是否捕捉）…"
                miss += 1
                # 模板失配时的兜底：指令栏右下角稳定有「逃走」，用它确认「我在战斗页」。
                # 没有这层，模板一旦在真机上分数不够，整场会卡到 180 秒超时。
                if miss >= 2 and self._now() >= ocr_backoff:
                    ocr_backoff = self._now() + 0.8
                    if self._ocr_here("battle_escape", ("逃走",)):
                        key = "战斗"
                        self.log("see", f"{label}：模板没命中，但 OCR 认出「逃走」→ 按战斗页处理")
                    elif self._ocr_here("battle_cheer", ("助威", "应援", "加油")):
                        key = "助威"
                        self.log("see", f"{label}：模板没命中，但 OCR 认出「助威」→ 己方倒下，按 A 助威")
                    elif self._ocr_here("event_panel", ("换上哪只", "替换哪只", "要替换",
                                                       "选择宝可梦", "哪只宝可梦")):
                        # 战斗页里冒出“选择宝可梦”说明误触了换人菜单；
                        # 此刻一个 A 就会把第一只选上场，必须立刻停。
                        self.last_error = ("战斗里出现了「选择宝可梦」页 → 可能误触换人菜单；"
                                           "为免把宝可梦换上场/带走，已停下，请手动处理")
                        self.log("error", self.last_error)
                        self._dump_frame("battle_party")
                        raise StopRequested
            else:
                miss = 0
                blind = 0
            # 卡死检测：同一个界面反复命中同一个词，说明按 A 没推动，别再空按
            if key:
                same = same + 1 if key == last_key else 1
                last_key = key
            else:
                same, last_key = 0, ""
            if same >= 15:
                self.last_error = f"{label}卡住了：连续 {same} 次停在「{key}」，已停下"
                self.log("error", self.last_error)
                self.log("warn", "排查：①刚插拔过 NS 底座 → 工具 ⚙ → 重启板子（软）；"
                                 "②板子固件可能不是带 USB 补丁的版本；③板子没通电/不在蓝牙范围")
                return False

            if key in ("捕捉", "是否捕捉"):
                self.log("see", f"{label}：命中「{key}」（{score:.0f} 分）→ 进入捕捉阶段")
                return True
            if key in ("冒险失败", "失去了踪影"):
                self.log("warn", f"{label}失败：命中「{key}」（{score:.0f} 分），按失败处理")
                self._sleep(2500)
                return False
            if key == "助威":
                self.log("see", f"{label}：命中「助威」（{score:.0f} 分）→ 己方倒下，按 A 助威")
                self.press("A", note="助威", wait_ms=1800)
                self.say("宝可梦濒死，助威中…")
                same, last_key = 0, ""      # 这是正常回合，不是卡死
                continue
            if key == "战斗":
                self.log("see", f"{label}：命中「战斗」（{score:.0f} 分）→ 指令栏可见，开招式菜单")
                self._turn(node, index, final)
                same, last_key = 0, ""      # 同上：多个回合都会命中「战斗」，不能当卡死
                continue
            # 没认出指令栏：只有「对话框里确实有字」才按一次 A 推进，
            # 其余时间只等不按——绝不盲按。
            blind += 1
            if self._now() >= dialog_at:
                dialog_at = self._now() + 1.5
                self._ocr_here("event_panel", ("。", "！", "…"))
                txt = (self._last_see.get("event_panel") or {}).get("text") or ""
                if len(txt.strip()) >= 4:
                    self.log("see", f"{label}：对话框有字「{txt.strip()[:14]}」→ 按 A 推进")
                    self.press("A", note="推进对话", wait_ms=800)
                    continue
            # 战斗动画期间认不出指令栏是正常现象：约 40 秒才提示一次，避免刷屏
            if blind % 120 == 0:
                best = max(self.last_scores.values(), default=0.0)
                self.log("info", f"{label}：仍在等待指令栏出现（最高分 {best:.0f}），只等不按键")
            self._sleep(350)
        self.log("warn", f"{label}超时：300 秒内既没进捕捉也没判失败")
        return False

    def _turn(self, node: dict[str, Any], index: int, final: bool = False) -> None:
        """④ 出招。三批普通战和神兽战都能极巨化，区别只在参数。"""
        self.state = f"{self._stage_name(index, final)}·选招"
        # 打开招式菜单必须**确认真的打开了**：
        # 指令栏上 A 选中的是当前高亮项，光标若停在「宝可梦」上就会打开队伍页，
        # 再按一下 A 就等于“选一只宝可梦继续战斗”。确认方式是看到招式光标或极巨按钮；
        # 认不出时按 B 退回指令栏重试，绝不在这页按方向键。
        self.say("战斗开始：打开招式菜单…")
        opened = False
        for attempt in range(2):
            if not self._ensure_cmd_on_battle():
                self.last_error = "指令栏高亮认不出，已在按 A 前停下（避免误进宝可梦/逃走）"
                self.log("error", self.last_error)
                self._dump_frame("cmd_sel_fail")
                raise StopRequested
            self.press("A", note="打开招式菜单", wait_ms=120)
            # 不再等四行属性 OCR；光标箭头出现就说明菜单可操作了。
            end = self._now() + 3.0
            while self._now() < end:
                self._check()
                # 菜单展开动画期间单次读数会短暂指到别的行；必须等同一位置
                # 持续稳定后才能按方向键，不能看到一次箭头就当成当前位置。
                # 展开动画可能停在同一读数数百毫秒后才切到真正初始行；
                # 首读必须比普通转向等待更久，不能只凭“连续两次一样”就信。
                cur = self._stable_move_cursor(quiet_ms=900, query_timeout=3.2)
                if not cur:
                    # 没看到技能行游标时先识别焦点：若稳定停在左侧极巨化
                    # 按钮，只按 RIGHT 回技能行并重新读数，绝不按 A。
                    cur = self._recover_move_cursor_from_dynamax()
                if cur:
                    opened = True
                    self.log("see", f"招式菜单已可操作（光标第 {cur} 招）")
                    break
                self._sleep(80)
            if opened:
                break
            if self._ocr_here("battle_escape", ("逃走",)):
                self.log("warn", "指令栏还在 → A 没打开菜单，重新确认光标再试一次")
                continue
            self.log("warn", "指令栏不在了但没看到招式光标 → 按 B 退回指令栏重试")
            self.press("B", note="退回指令栏", wait_ms=120)
            self._sleep(200)
        if not opened:
            self.last_error = "没能确认招式菜单已打开（没看到招式光标），已停下"
            self.log("error", self.last_error)
            self._dump_frame("move_menu_fail")
            raise StopRequested

        # 极巨化按钮在招式列表左侧。2026-12-05 改：**每回合都检查**。
        # 原来第一回合没充满能量时记一次「这场不极巨」，后面回合就再也不试了；
        # 正确行为是这回合没能量就正常出招，下回合充满时再按 LEFT+A。
        if node.get("dynamax") and not self._dynamaxed:
            dm_key, dm_score = self._hit(("极巨准备",))
            if dm_key:
                self.log("see", f"命中「极巨准备」（{dm_score:.0f} 分）→ 尝试极巨化")
                activated = False
                for attempt in range(2):
                    # 光标可能在招式行，也可能已经停在极巨化图标上；
                    # LEFT 会切到图标，A 只会在能量可用时真正确认。
                    self.press("LEFT", note="切到极巨化", wait_ms=400)
                    self.press("A", note="确认极巨化", wait_ms=1400)
                    if self._hit_gone(("极巨准备",), 2.5):
                        activated = True
                        break
                    self.log("warn", f"极巨化未生效（第 {attempt + 1} 次，可能能量不足/已用过）")
                if activated:
                    self._dynamaxed = True
                    self.log("see", "极巨化已确认，继续选招")
                    # 极巨化会重排招式面板，之前的招式记忆全部作废
                    self._move_sig = None
                    self._sleep(300)
                else:
                    # 不能极巨化时，光标会停在「极巨化」图标上。
                    # 必须 RIGHT 回到招式列表，再按目标位置重新选招，绝不能直接 A。
                    self.log("warn", "极巨化没有生效 → 按 RIGHT 返回招式列表，重新识别光标")
                    self.press("RIGHT", note="退出极巨化，回到招式列表", wait_ms=550)
                    self._dynamaxed = False
                    self._sleep(250)
            else:
                self.log("see", f"本回合没看到「极巨准备」（最高 {dm_score:.0f} 分）→ "
                                "正常出招，下回合再试")

        slot = int(node.get("move") or 1)
        if str(node.get("move_mode") or "fixed") == "effective":
            slot = self._best_move_slot()
        else:
            self.log("info", f"按方案固定出第 {slot} 招")
        # 不能再用“光标 4 按 ↓1 次就到 1”的循环假设：实测招式面板到底后
        # 不循环，4 再按 ↓ 仍停在 4，随后 A 就选错招。
        # 现在逐格移动、每按一次都重新读光标，方向由目标位置决定；
        # 认不出/没移动就停下，绝不带着不确定的光标按 A。
        if not self._move_to_slot(slot):
            # 不停止整趟：退回指令栏，下一次循环重新开菜单再选。
            self.log("warn", f"本次没能确认第 {slot} 招，按 B 退回指令栏重选（不按 A）")
            self._dump_frame("move_select_retry")
            self.press("B", note="退回指令栏，重新选招", wait_ms=700)
            return
        self._move_sig = (int(node.get("index") or 0), slot)
        self._sleep(80)
        self.press("A", note=f"使出第 {slot} 招", wait_ms=200)
        self.say(f"战斗中：使出第 {slot} 招…")
        # 出招后若弹出「选择目标」，顶部神兽名字和中间已选目标名字会同时出现。
        # 两者一致 = 光标在敌方，按一次 A 确认；不一致绝不按方向键（怕打到队友），直接停。
        self._confirm_target()
        self.log("info", f"第 {slot} 招已出（目标确认完成），等回合结束")
        self._timing_turn += 1
        key = "final" if final else f"b{index}"
        label = f"{self._stage_name(index, final)}·第 {self._timing_turn} 次选择技能"
        self._timing_mark(f"{key}.skill.{self._timing_turn}.m{slot}", f"{label}（第 {slot} 招）")
        # 只是状态提示，不新增按键或等待：出招后等候战斗动画，下一轮可能再选招、应援或进入捕获。
        self.state = f"{self._stage_name(index, final)}·等待后续：选招 / 应援 / 捕获"

    def _read_roi_text(self, roi_key: str) -> str:
        frame = self._frame()
        if frame is None:
            return ""
        info = self.ocr.probe(frame, ROI[roi_key], ())
        return _dlg_norm(str(info.get("raw") or ""))

    def _target_state(self) -> str:
        """目标选择页状态：match=顶部与已选目标同名；mismatch=不同名；none=没读出。"""
        top = self._read_roi_text("battle_top_name")
        tgt = self._read_roi_text("battle_target_name")
        if len(top) < 2 or len(tgt) < 2:
            return "none"
        if top == tgt or top in tgt or tgt in top:
            return "match"
        return "mismatch"

    def _target_page_here(self) -> bool:
        """是不是「选择宝可梦」目标页：目标框里一定有「有效果 / 效果不好」。"""
        return bool(self._ocr_here("battle_target_info", ("效果",)))

    def _confirm_target(self) -> None:
        """出招后的目标页：认出这一页 → 立即按 A，不再等名字 OCR。"""
        # 目标框里的「效果」是这一页独有的锚点。只查这一个 ROI，
        # 不再同时读顶部/目标名字（那会多花 1~2 秒）。
        end = self._now() + 3.0
        seen = False
        while self._now() < end:
            self._check()
            if self._target_page_here():
                seen = True
                break
            if self._ocr_here("battle_cmd", ("战斗", "助威", "是否捕捉", "冒险失败")):
                self.log("info", "没看到目标选择页 → 这招是自动锁定，不补按 A")
                return
            self._sleep(80)
        if not seen:
            # 只在 3 秒完全没认出时做一次名字兜底，避免目标页字体/描边
            # 让「效果」OCR 漏读；正常识别路径不会多花这两次 OCR。
            if self._target_state() == "match":
                seen = True
            elif not self._ocr_here("battle_cmd", ("战斗", "助威", "是否捕捉", "冒险失败")):
                # 最后一战/多目标页的四个目标卡和普通「效果」框布局不同，
                # ROI 可能漏读；没有指令栏说明还没回到战斗页，补一次 A 确认目标。
                self.log("warn", "目标页特征没读出，但指令栏不在 → 兜底按一次 A 确认目标")
                self.press("A", note="确认目标（布局兜底）", wait_ms=150)
                return
            else:
                self.log("info", "没看到目标选择页 → 按自动锁定处理，不补按 A")
                return
        self.log("see", "目标页已识别 → 立即按 A 放技能")
        self.press("A", note="确认目标", wait_ms=150)
        # 按 A 后页面切到出招/动画需要一点时间：最多轮询约 1.1 秒等目标页消失，
        # 消失即结束；一直没消失才补按一次 A（避免动画未切走就误判重试）。
        _gone_deadline = self._now() + 1.1
        while self._now() < _gone_deadline:
            self._sleep(220)
            if not self._target_page_here():
                self.log("see", "技能已放出（目标页消失）")
                return
        self.log("warn", "按 A 后约 1 秒目标页仍在 → 再按一次 A，不按方向键")
        self.press("A", note="确认目标（重试）", wait_ms=150)

    # 只认所有招式条最左侧“凸出来”的深色 > 游标，不读技能条内部的文字/图标。
    # 真帧里游标芯包围盒约 53×69、填充率约 0.48；1920 空间位于 x≈1248..1316。
    _MOVE_CURSOR_X = (0.642, 0.695)
    _MOVE_CURSOR_NORMAL_Y = (0.653, 0.750, 0.840, 0.930)
    _MOVE_CURSOR_MAX_Y = (0.646, 0.729, 0.826, 0.924)
    # 左侧「极巨化」按钮上的焦点游标。真帧芯约53×69、面积约1744，位于
    # (1007,906)..(1060,975)；大按钮图标本体约15000像素，必须排除。
    _DYNAMAX_CURSOR_ROI = (0.49, 0.56, 0.79, 0.99)

    _CMD_BANDS = ((735, 825), (840, 930), (960, 1050))

    def _cmd_sel(self) -> int | None:
        """指令栏高亮第几项：1=战斗 2=宝可梦 3=逃走（认不出返回 None）。

        两种判据：
          ① 选中项是黑底（_menu_selected 的亮度判断）
          ② 选中项左侧有白色「>」箭头（黑底判断失灵时兜底）
        """
        # 必须先确认真的是战斗指令栏（右侧有「逃走」）。招式界面／极巨化
        # 图标上也有深浅区域，旧判据只按位置猜高亮，曾把那里错认成指令栏
        # 第2项，随后在焦点仍位于极巨化时按 A，意外触发了极巨化。
        if not self._ocr_here("battle_escape", ("逃走",)):
            return None
        sel = self._menu_selected(self._CMD_BANDS, x0=1560, x1=1845)
        if sel is not None:
            return sel
        frame = self._frame()
        if frame is None:
            return None
        fh, fw = frame.shape[:2]
        kx, ky = fw / 1920.0, fh / 1080.0
        best, best_i = 0.0, None
        for i, (y0, y1) in enumerate(self._CMD_BANDS, 1):
            roi = frame[int(y0 * ky):int(y1 * ky), int(1495 * kx):int(1555 * kx)]
            if roi.size == 0:
                continue
            white = float((roi.min(axis=2) > 210).mean())
            if white > best:
                best, best_i = white, i
        return best_i if best >= 0.06 else None

    def _stable_cmd_sel(self, quiet_ms: int = 320, query_timeout: float = 1.6) -> int | None:
        """指令栏高亮也要持续稳定；按 B 返回后的动画帧不能立即当作光标状态。"""
        end = self._now() + float(query_timeout)
        last = 0
        held_since = 0.0
        while self._now() < end:
            self._sleep(120)
            cur = int(self._cmd_sel() or 0)
            now = self._now()
            if cur:
                if cur != last:
                    last, held_since = cur, now
                elif now - held_since >= quiet_ms / 1000.0:
                    return cur
            else:
                last, held_since = 0, 0.0
        return None

    def _ensure_cmd_on_battle(self) -> bool:
        """确认「战斗」高亮后才允许 A；每次最多一格，按后重新稳定确认。"""
        for _ in range(3):
            sel = self._stable_cmd_sel()
            if sel == 1:
                return True
            if sel is None:
                return False
            self.press("UP" if sel > 1 else "DOWN",
                       note="指令栏光标移回「战斗」", wait_ms=220)
            self._sleep(280)
        return self._stable_cmd_sel() == 1

    def _stable_move_cursor(self, quiet_ms: int = 600, query_timeout: float = 2.4) -> int:
        """等光标在同一格持续 quiet_ms 才返回；动画、转向和采集延迟中的跳数一律不算。"""
        end = self._now() + float(query_timeout)
        last = 0
        held_since = 0.0
        while self._now() < end:
            self._sleep(120)
            cur = self._move_cursor_slot()
            now = self._now()
            if cur:
                if cur != last:
                    last, held_since = cur, now
                elif now - held_since >= quiet_ms / 1000.0:
                    return cur
            else:
                last, held_since = 0, 0.0
        return 0


    def _dynamax_cursor_focused(self) -> bool:
        """游标是否停在左侧「极巨化」按钮上；只读画面，不按任何键。"""
        frame = self._frame()
        if frame is None:
            return False
        fh, fw = frame.shape[:2]
        try:
            import cv2
        except Exception:  # noqa: BLE001
            return False
        x0, x1, y0, y1 = self._DYNAMAX_CURSOR_ROI
        roi = frame[int(y0 * fh):int(y1 * fh), int(x0 * fw):int(x1 * fw)]
        if roi.size == 0:
            return False
        core = (roi.max(axis=2) < 50).astype(np.uint8)
        try:
            count, labels, stats, _ = cv2.connectedComponentsWithStats(core, 8)
        except Exception:  # noqa: BLE001
            return False
        scale = max(0.25, (fw * fh) / float(1920 * 1080))
        for i in range(1, count):
            x, y, w, h, area = [int(v) for v in stats[i]]
            if h < 0.045 * fh or w < 0.020 * fw:
                continue
            aspect = w / float(max(1, h))
            fill = area / float(max(1, w * h))
            # 上限区分焦点箭头(约1750)与圆形的极巨化按钮图标(约15000)。
            if (900 * scale <= area <= 4000 * scale
                    and 0.55 <= aspect <= 0.95 and 0.32 <= fill <= 0.68):
                return True
        return False

    def _stable_dynamax_cursor_focus(self, quiet_ms: int = 320,
                                      query_timeout: float = 1.4) -> bool:
        """极巨化按钮焦点也要持续稳定，不能见一帧黑形就当确认。"""
        end = self._now() + float(query_timeout)
        last = False
        held_since = 0.0
        while self._now() < end:
            self._sleep(120)
            cur = self._dynamax_cursor_focused()
            now = self._now()
            if cur:
                if not last:
                    last, held_since = True, now
                elif now - held_since >= quiet_ms / 1000.0:
                    return True
            else:
                last, held_since = False, 0.0
        return False

    def _recover_move_cursor_from_dynamax(self) -> int:
        """确认焦点在极巨化按钮后，只按一次 RIGHT 回技能行并重新读游标。

        方向键不会确认极巨化；这里绝不按 A。RIGHT 是游戏里从左侧按钮返回
        右侧技能列表的方向。如果一次没回去或读数不稳定，就返回 0 交给上层
        按 B 退出，不盲试其它方向。
        """
        if not self._stable_dynamax_cursor_focus():
            return 0
        self.log("see", "游标稳定停在左侧「极巨化」按钮（不是招式行，绝不按 A）→ 按 RIGHT 返回技能行")
        self.press("RIGHT", note="从极巨化按钮返回技能行", wait_ms=200)
        self._sleep(320)
        cur = self._stable_move_cursor(quiet_ms=700, query_timeout=2.4)
        if cur:
            self.log("see", f"按 RIGHT 已从极巨化按钮回到技能行，游标稳定在第 {cur} 招")
            return cur
        if self._dynamax_cursor_focused():
            self.log("warn", "按 RIGHT 后游标仍在「极巨化」按钮 → 不重试方向键，交给上层退回指令栏")
        else:
            self.log("warn", "按 RIGHT 后仍无法稳定确认技能行 → 不猜位置、不按 A")
        return 0

    def _move_menu_ready(self) -> bool:
        """四行招式是否都已经出现（属性文字至少读到 3 行）。

        菜单展开动画没结束时，光标位置和行数都不可靠；这里宁可多等 200ms，
        也不在只出现两行时按方向键/A。
        """
        frame = self._frame()
        if frame is None:
            return False
        seen = 0
        for rect in MOVE_ATTR_SLOTS:
            try:
                if len(self.ocr.text(frame, rect).strip()) >= 1:
                    seen += 1
            except Exception:  # noqa: BLE001
                pass
        return seen >= 3

    def _step_move(self, target: int, cur: int) -> int:
        """短按单步 + 等稳定后再读，闭环走到 target。返回稳定确认的位置，失败返回 0。

        旧实现按一次就接受第一个“变化的读数”，而菜单转向动画会短暂读到中间行；
        接着又把 90ms 的按住当成单步，可能一格跳多格。旧兜底还无条件连按四次
        方向键，错上加错。这里每次只发一次短按，等画面真正停稳再决定下一步；
        看不到变化只重试同一方向，过冲则按新位置反向修正，绝不靠盲按次数凑位置。
        """
        for presses in range(1, 9):
            if cur == target:
                return cur
            if cur not in (1, 2, 3, 4):
                return 0
            direction = "DOWN" if target > cur else "UP"
            before = cur
            # 沿用其他菜单已验证的默认按键时长；问题根因是箭头误判，不再用
            # 未经实机充分验证的超短按。每次只发一次，按后等稳定再决定。
            self.press(direction, note=f"招式光标 {before} 向目标第 {target} 招微调", wait_ms=0)
            self._sleep(360)       # 给游戏和采集链路留出按键后刷新画面的时间
            # 极巨化后的极巨招式菜单换行动画比普通招式菜单久（实机失败截图里
            # 光标已经停到目标行，但 2.4 秒稳定窗口没等到就按 B 退回了）。
            # 先延长原地稳定确认；不追加方向键，避免在动画中过冲。
            cur = self._stable_move_cursor(quiet_ms=600, query_timeout=4.5)
            if not cur:
                self.log("info", "方向键后光标稳定较慢 → 原地继续等，不追加方向键")
                self._sleep(400)
                cur = self._stable_move_cursor(quiet_ms=700, query_timeout=2.8)
            if not cur:
                self.log("warn", f"方向键后光标读数未稳定（第 {presses} 次），不继续按")
                return 0
            if cur == before:
                self.log("warn", f"第 {presses} 次方向键后画面仍停在第 {cur} 招，等稳定后重试")
            else:
                self.log("see", f"短按 {direction} 后稳定在第 {cur} 招（目标第 {target} 招）")
        return cur if cur == target else 0

    def _move_to_slot(self, target: int) -> bool:
        """等菜单和光标稳定后，用短按方向键闭环移动到目标招式。

        不再用“连续回顶再固定步数下移”的盲按兜底；任何一次读数不稳定、
        移动未生效或过冲修正失败，都返回 False 让上层按 B 重开菜单重选，
        绝不在没有稳定确认目标行的情况下按 A。
        """
        target = int(target)
        if target < 1 or target > 4:
            return False
        cur = self._stable_move_cursor(quiet_ms=700, query_timeout=4.0)
        if not cur:
            # 游标不在招式行时先稳定识别它是否在左侧极巨化按钮上；确认后
            # 才按 RIGHT 返回并重新读技能行。其它未知位置仍不盲按任何键。
            cur = self._recover_move_cursor_from_dynamax()
        if not cur:
            self.log("warn", "招式菜单的游标不在可确认的技能行或极巨化按钮 → 不猜方向键或 A，退回指令栏重选")
            return False
        self.log("see", f"招式光标稳定确认在第 {cur} 招（目标第 {target} 招）")
        moved = self._step_move(target, cur)
        if moved != target:
            self.log("warn", f"闭环移动后仍无法稳定确认第 {target} 招（最后稳定位置 {moved or '未知'}）→ 不按 A")
            return False
        # 到达后不能立刻出招：再等一个完整稳定窗口，确认没有晚到的输入/连发继续移动。
        final = self._stable_move_cursor(quiet_ms=650, query_timeout=4.0)
        if final != target:
            self.log("warn", f"到达后复查光标不稳定（目标 {target}，复查 {final or '未知'}）→ 不按 A")
            return False
        self.log("see", f"招式光标已稳定停在第 {target} 招")
        return True

    def _move_cursor_slot(self) -> int:
        """当前招式光标停在第几招（1..4）；认不出返回 0。

        所有招式条最左端外面都只有同一个凸出的深色「>」形游标；颜色会变的是
        技能条，不是游标。这里只在这个小区域找接近纯黑、细高的连通形状，
        不读取白底、技能名、威力或图标，也不把任何技能属性颜色写死。
        """
        frame = self._frame()
        if frame is None:
            return 0
        # 左侧极巨化按钮锁定焦点时绝不把其它暗形当成某个技能；必须先
        # 交给恢复流程按 RIGHT 回到技能行，再继续正常选招。
        if self._dynamax_cursor_focused():
            return 0
        fh, fw = frame.shape[:2]
        try:
            import cv2
        except Exception:  # noqa: BLE001
            return 0
        xs = slice(int(self._MOVE_CURSOR_X[0] * fw), int(self._MOVE_CURSOR_X[1] * fw))
        scores = [0.0, 0.0, 0.0, 0.0]
        for ys in (self._MOVE_CURSOR_NORMAL_Y, self._MOVE_CURSOR_MAX_Y):
            for slot, yc in enumerate(ys, 1):
                y = int(yc * fh)
                hh = max(8, int(0.050 * fh))
                roi = frame[max(0, y - hh):min(fh, y + hh), xs]
                if roi.size == 0:
                    continue
                mx = roi.max(axis=2)
                core = (mx < 50).astype(np.uint8)
                try:
                    count, labels, stats, _ = cv2.connectedComponentsWithStats(core, 8)
                except Exception:  # noqa: BLE001
                    continue
                for i in range(1, count):
                    x, yy, w, h, area = [int(v) for v in stats[i]]
                    # 真帧左侧凸出游标约 53×70、面积约1750；(w/h)≈0.76、
                    # 面积/包围盒≈0.48。文字/图标碎片更矮或更窄，白底不参与。
                    if h < 0.045 * fh or w < 0.020 * fw or area < 900:
                        continue
                    aspect = w / float(max(1, h))
                    fill = area / float(max(1, w * h))
                    if 0.55 <= aspect <= 0.95 and 0.32 <= fill <= 0.68:
                        if area > scores[slot - 1]:
                            scores[slot - 1] = float(area)
        order = sorted(range(4), key=lambda i: scores[i], reverse=True)
        best = order[0]
        if scores[best] <= 0:
            return 0
        second = scores[order[1]]
        if second > 0 and second >= scores[best] * 0.75:
            return 0    # 两行同时像游标：正在移动/残影，宁可等稳定也不猜
        return best + 1

    def _best_move_slot(self) -> int:
        """按招名下方的属性词挑：效果绝佳 > 有效果 > 无属性词（中性）。

        属性词是文字，OCR 单行 20~50ms，比原来 8 个图标模板稳，也不会因为
        图标重采而对不上。第 4 招常是变化招，没有属性词，按中性处理。
        """
        frame = self._frame()
        if frame is None:
            return 1
        best_slot, best_rank = 1, 0
        ranks = []
        for slot, rect in enumerate(MOVE_ATTR_SLOTS, 1):
            txt = self.ocr.text(frame, rect)
            if "绝佳" in txt:
                rank = 3
            elif "不好" in txt:
                rank = 0
            elif "有效果" in txt:
                rank = 2
            else:
                rank = 0
            ranks.append(("绝佳" if rank == 3 else "有效果" if rank == 2 else "无词") if txt else "空")
            if rank > best_rank:
                best_rank, best_slot = rank, slot
        detail = " / ".join(f"{i}:{t}" for i, t in enumerate(ranks, 1))
        if best_rank:
            self.log("see", f"自动选招：读到属性词 [{detail}] → 取第 {best_slot} 招")
        else:
            self.log("see", f"自动选招：读到属性词 [{detail}]，没有克制加成 → 用第 1 招")
        return best_slot

    def _read_ball_name(self, strict: bool = False, fresh: bool = False) -> str:
        """读选球列表当前球名；只解析 OCR 原文，不把描述里的其他球名当当前球。"""
        # 这里故意不传关键词：关键词匹配会把描述里的「超级球」等误当成当前球。
        # fresh=True 绕过页面级 OCR 缓存：方向键只改球名/说明的小区域，全屏下采样
        # 可能不足以刷新 _frame_tok，沿用旧缓存会一直把第一颗球当成当前球。
        self._ocr_here("ball_name", (), force=fresh)
        info = self._last_see.get("ball_name") or {}
        raw = str(info.get("raw") or info.get("text") or "").strip()
        compact = "".join(raw.split())
        if not compact:
            return ""
        # 按“第一次出现的位置”取球名：标题在最上面，描述在后面。
        found = [(compact.find(name), name) for name in BALL_NAMES if name in compact]
        if found:
            return min(found, key=lambda x: x[0])[1]
        if strict:
            return ""
        # 近似匹配只做兜底；阈值提高，避免高级/等级、速度/快速互相误判
        try:
            import difflib
            best, ratio = "", 0.0
            for name in BALL_NAMES:
                r = difflib.SequenceMatcher(None, name, compact).ratio()
                if r > ratio:
                    best, ratio = name, r
            if ratio >= 0.80:
                return best
        except Exception:  # noqa: BLE001
            pass
        return ""

    def _read_ball_name_settled(self, timeout: float = 1.2,
                                min_wait: float = 0.0) -> str:
        """方向键后等球名稳定，再连续两次读到同一名字才算确认。

        球列表换球时名字/说明会先变化，短时间抓帧可能读到空串。此前每按一次
        只读一次，读空就继续按，最后绕回第一颗仍只认得出第一颗；用户设置的
        「月亮球」明明在列表里也会被漏掉。这里改为在原位置轮询，读不到当前
        球名就绝不继续往前按。
        """
        if min_wait > 0:
            self._sleep(int(min_wait * 1000))
        attempts = max(2, int(max(0.0, float(timeout)) / 0.15) + 1)
        last, streak = "", 0
        for i in range(attempts):
            name = self._read_ball_name(fresh=True)
            if name:
                streak = streak + 1 if name == last else 1
                last = name
                if streak >= 2:
                    return name
            else:
                last, streak = "", 0
            if i + 1 < attempts:
                self._sleep(150)
        return ""

    def _pick_ball(self, target: str, direction: str = "right") -> bool:
        """按一个方向找指定球。

        判定一圈：每读到过一个球名就记下来；同一个方向继续走后再次读到读过的
        球名，说明已经绕完一圈。某个位置暂时读不出球名时**继续往前扫**，不能
        因为一个球没读出文字就停下；只有整圈都读不到任何球名才停止。
        球种不限：目标是未知球名时，只要读到任意一个球名就返回；找不到目标
        但读到过其他球名时，也在绕圈结束时使用当时确认到的球。
        返回 False 表示没找到目标或目标不限（当前确认的球名见 self._last_ball）。
        """
        target = str(target or "精灵球").strip() or "精灵球"
        direction = "left" if str(direction or "right").lower() == "left" else "right"
        self._last_ball = ""
        known_target = target in BALL_NAMES
        if not known_target:
            self.log("warn", f"选球：方案球名「{target}」不在已知球名中；球种不限，按识别到的实际球使用")

        first = ""
        seen: set[str] = set()
        name = self._read_ball_name_settled(timeout=1.2)
        if name:
            first = name
            seen.add(name)
            self._last_ball = name
            self.log("see", f"选球：第一颗是「{first}」（方向 {direction}）")
            if known_target and name == target:
                self.log("see", f"选球：识别到「{target}」（方向 {direction}）")
                return True
            if not known_target:
                self.log("see", f"选球：识别到当前球「{name}」（球种不限）")
                return False

        for moved in range(1, BALL_SCAN_MAX + 1):
            self.press(direction.upper(), note=f"下一颗球（{direction}）", wait_ms=300)
            name = self._read_ball_name_settled(timeout=1.5, min_wait=0.2)
            if not name:
                # 单个球名读空不是停机条件：继续扫，直到读到别的球名或整圈都读不出。
                if not seen and moved >= len(BALL_NAMES) + 4:
                    break
                continue
            self._last_ball = name
            if not first:
                first = name
                self.log("see", f"选球：读到可识别球「{first}」（方向 {direction}）")
            if known_target and name == target:
                self.log("see", f"选球：识别到「{target}」（方向 {direction}）")
                return True
            if not known_target:
                self.log("see", f"选球：识别到当前球「{name}」（球种不限）")
                return False
            if name in seen:
                self.log("warn", f"球列表已绕回读过的「{name}」，没找到「{target}」→ 当前停在「{name}」")
                return False
            seen.add(name)

        if not seen:
            # 连一个球名都没读到，才能判定“球列表识别不到文字”并安全停止。
            self._last_ball = ""
            self.log("warn",
                     f"选球：球列表走了 {moved} 步仍读不到任何球名 → 停止，不盲投")
            return False

        # 已经读到过球名，只是长时间没碰到重复/目标：再扫一圈，直到重新确认一个当前球名。
        # 不能因为“没找到指定球”就停，也不能拿很久以前的位置名字冒充当前球。
        for _ in range(BALL_SCAN_MAX):
            self.press(direction.upper(), note=f"继续找可识别的球（{direction}）", wait_ms=300)
            name = self._read_ball_name_settled(timeout=1.5, min_wait=0.2)
            if not name:
                continue
            self._last_ball = name
            if known_target and name == target:
                self.log("see", f"选球：识别到「{target}」（方向 {direction}）")
                return True
            self.log("warn", f"选球：没找到「{target}」，继续扫描后停在已识别球「{name}」")
            return False

        self._last_ball = ""
        self.log("warn", "选球：继续扫描一圈仍读不到当前球名 → 停止，不盲投")
        return False

    def _choose_ball_for_throw(self, target: str, direction: str = "right") -> str:
        """选定真正要投的球；只有确实读到一个球名才返回，绝不按“第一颗”盲投。"""
        target = str(target or "精灵球").strip() or "精灵球"
        if self._pick_ball(target, direction):
            self.log("info", f"选球：已确认指定球「{target}」")
            return target
        actual = str(getattr(self, "_last_ball", "") or "").strip()
        if not actual:
            self.last_error = (
                f"选球失败：没找到「{target}」，而且球列表里读不到当前球名；"
                "无法确认实际用哪颗球，已停止（一个球都没投）"
            )
            self.log("error", self.last_error)
            self._dump_frame("ball_pick_unreadable")
            raise StopRequested
        self.log("warn", f"选球：没找到指定球「{target}」，改用已识别球「{actual}」投球")
        self._dump_frame("ball_pick_miss")
        return actual

    def _stage_capture(self, node: dict[str, Any], final: bool) -> None:
        """⑤ 捕捉与替换。按球名在球列表里逐个识别；默认精灵球，球种不限但必须读到球名。"""
        idx = int(node.get("index") or 0)
        mode = str(node.get("capture") or ("ball" if final else "skip"))
        stage_prefix = self._stage_name(idx, final)
        # 战斗刚结束、走到捕获选择页：直接告诉玩家这批是否要捕获（只改展示提示）。
        self.state = f"{stage_prefix}·" + ("战斗结束-捕获" if mode == "ball" else "战斗结束-不捕获")
        self.phase = "处理宝可梦"
        self.step = 4 if final else idx
        self.detail = "等待「是否捕捉」…"
        self.log("info", f"【⑤ 捕捉】方案={mode}")
        if mode != "ball":
            # 用户实测：这一页只能 ↓ 到「不捕捉」再 A，B 取消不了。
            # 但 ↓ 会被动画吃掉 —— 没移动就按 A 会变成“捕捉”。所以按完 ↓ 先确认高亮动了。
            self.log("info", "不捕捉：按 ↓ 移到「不捕捉」再 A")
            self.say("打完了：不抓，退出中…")
            moved = False
            sel = self._cap_sel()
            if sel == 2:
                moved = True
            else:
                before = self._cap_pixels()
                for attempt in range(3):
                    self.press("DOWN", note="选不捕捉", wait_ms=400)
                    sel = self._cap_sel()
                    after = self._cap_pixels()
                    if sel == 2:
                        moved = True
                        break
                    if before is not None and after is not None and after.shape == before.shape:
                        if float(np.abs(after - before).mean()) > 1.5:
                            moved = True
                            break
                    self.log("warn", f"按 ↓ 后没看到高亮移到「不捕捉」（第 {attempt + 1} 次）→ 再按一次 ↓")
                    before = after
            if not moved:
                self.last_error = ("按 ↓ 没能把光标移到「不捕捉」，此刻按 A 会变成捕捉；"
                                   "已停下，请手动选择")
                self.log("error", self.last_error)
                self._dump_frame("capture_fail")
                raise StopRequested
            done = False
            for attempt in range(2):
                self.press("A", note="确认不捕捉", wait_ms=800)
                if self._wait_dialog_text(("决定不捕捉", "继续前进"), 1.5):
                    self.log("see", "对话确认：已决定不捕捉 → 继续前进")
                    done = True
                    break
                if self._hit_gone(("是否捕捉", "捕捉"), 3.0):
                    done = True
                    break
                self.log("warn", f"捕捉提示没消失（第 {attempt + 1} 次），再按一次 A")
                self._sleep(400)
            if not done:
                self.last_error = "捕捉页没过去，已停下（避免乱按丢球）"
                self.log("error", self.last_error)
                raise StopRequested
            return

        right = int(node.get("ball_right") or 0)
        target = str(node.get("ball_name") or "精灵球").strip() or "精灵球"
        direction = "left" if str(node.get("ball_dir") or "right").lower() == "left" else "right"
        # 保险：结算列表已经出现时，A 会打开宝可梦菜单而不是球列表
        if self._hit(("捉到",))[0]:
            self.last_error = "捕捉阶段异常：画面已是「捉到宝可梦了」结算列表（没有「是否捕捉」）→ 已停下"
            self.log("error", self.last_error)
            self._dump_frame("capture_settle_unexpected")
            raise StopRequested
        self.log("info", f"捕捉：进列表，方向 {direction}，按名字找「{target}」")
        if right > 0:
            self.log("info", f"（旧设置里的右键 {right} 次已忽略，改按球名识别）")
        self.detail = "球列表中：按名字找球…"
        self.press("A", note="进入球列表", wait_ms=1000)
        if not self._hit_gone(("是否捕捉", "捕捉"), 1.5):
            self.log("warn", "按 A 没进到球列表，再按一次")
            self.press("A", note="进入球列表", wait_ms=1000)
            if not self._hit_gone(("是否捕捉", "捕捉"), 1.5):
                self.last_error = "球列表没打开（捕捉提示还在），已停下（按右键会选错球）"
                self.log("error", self.last_error)
                raise StopRequested
        # 球列表已打开：接下来是按方案确认球并投球，提示具体操作；确认投球后切为“捕获中”。
        self.state = f"{stage_prefix}·按照要求投球"
        self._last_ball = ""
        self._choose_ball_for_throw(target, direction)
        # 选好球后就别再按右键了：多按一次可能把光标移到别的球
        done = False
        for attempt in range(2):
            # 确认已选好球并按下投球的同一时刻切到“捕获中”，覆盖投球动画到下一步之间的空档。
            # 只改提示，不改 press 的次数、等待或验证。
            if attempt == 0:
                self.state = f"{stage_prefix}·捕获中"
            self.press("A", note="投球", wait_ms=1800)
            if self._hit_gone(("是否捕捉", "捕捉"), 4.0):
                done = True
                break
            self.log("warn", f"投球后提示还在（第 {attempt + 1} 次），重试一次")
            self._sleep(400)
        if not done:
            self.last_error = "投球没生效（捕捉提示一直在），已停下"
            self.log("error", self.last_error)
            raise StopRequested
        self.say("投球捕捉中…")
        self._trip_catches.append({"boss": bool(final), "index": int(node.get("index") or 0)})

        if final:
            return
        # 等替换界面：这里**绝不能盲按 A**——替换界面后面就是选路页，A 会直接投票。
        # 节奏：读到对话就按句推进；读不到就 1.8 秒慢推；每轮都先确认是不是已经到选路页。
        end = self._now() + 30
        found = ""
        press_at = self._now() + 1.2
        while self._now() < end:
            self._check()
            if self._ocr_here("route_prompt", ("要走哪条路", "哪条路")):
                self.log("see", "捕获后已经到选路页 → 结束捕捉阶段（不再按 A）")
                return
            found = self._ocr_here("swap_opt", ("替换同行", "继续前进", "维持现状"))
            if found:
                break
            now = self._now()
            if now < press_at:
                self._sleep(150)
                continue
            txt = self._dialog_text()
            if not txt and not self._dlg_enabled:
                # 对话采集关闭时，捕捉推进不能整段失效；直接读对话 ROI。
                txt = self._ocr_text("event_panel")
            if not txt:
                # 没认出当前对话就不按（硬性规则：先识别，再按键）
                self._sleep(220)
                continue
            # ===== 硬性规则：**先识别，再按键** =====
            # 对话里出现「替换/交换」时绝不按 A（默认高亮=替换同行，一发 A 就换人）
            if any(w in txt for w in ("替换", "交换", "继续前进", "维持现状")):
                self.log("see", f"捕获对话命中「{txt[:12]}」→ 不再按 A，交给替换处理")
                found = "dialog"
                break
            # 按 A 推进，然后检查“页面有没有走到下一步”；没走到就再按
            prev_seq = self._dlg_seq
            prev_tok = self._frame_tok
            self.press("A", note="推进捕获对话", wait_ms=180)
            changed = False
            wait_end = self._now() + 0.9
            while self._now() < wait_end:
                self._check()
                if self._dlg_seq != prev_seq:      # 对话换句了 = 推进成功
                    changed = True
                    break
                if not self._dlg_enabled and self._frame_tok != prev_tok:
                    changed = True
                    break
                self._sleep(100)
            if not changed:
                # 对话没换句：可能是最后一句/新页面。只认明确的下一页
                if self._ocr_here("swap_opt", ("替换同行", "继续前进", "维持现状")):
                    found = True
                    changed = True
                elif self._ocr_here("route_prompt", ("要走哪条路", "哪条路")):
                    self.log("see", "捕获后已经到选路页 → 结束捕捉阶段（不再按 A）")
                    return
                elif self._ocr_here("event_panel", ("替换哪只", "换上哪只", "要替换",
                                                    "哪只宝可梦", "选择宝可梦")):
                    self.last_error = ("捕获对话里误确认了「替换同行」→ 已进入队伍选择页；"
                                       "为免换掉/带走宝可梦，已停下，请手动处理")
                    self.log("error", self.last_error)
                    self._dump_frame("swap_fail")
                    raise StopRequested
                if changed:
                    break
                self.log("warn", "按 A 后页面没变化 → 再按一次 A")
                press_at = self._now() + 0.3
            else:
                press_at = self._now() + 0.6
        if not found:
            # 没认到替换页：可能已经跳过去了（捕获后直接进战斗/选路），
            # 但绝不能带着可能的队伍页继续。确认一次，发现队伍页就停。
            if self._ocr_here("event_panel", ("替换哪只", "换上哪只", "要替换",
                                             "哪只宝可梦", "选择宝可梦")):
                self.last_error = "没认出替换页，但画面是队伍选择页 → 已停下，请手动处理"
                self.log("error", self.last_error)
                self._dump_frame("swap_fail")
                raise StopRequested
            self.log("warn", "30 秒内没等到替换界面（也不再盲按），交给下一阶段判断")
            return

        swap = bool(node.get("swap_after"))
        self.log("info", "捕到后" + ("换上场" if swap else "不换"))
        # 用户实测：这一页「不交换」= 按 B 直接取消；「交换」= 按 A。
        # 两处都不需要方向键/摇杆，按 B 也不会误选「替换同行」。
        if swap:
            # 用户确认：捕获后的「是否带走宝可梦进行战斗」页，
            # 默认光标就在「带走」，选带走只需要按 A。
            self.state = f"{stage_prefix}·按照要求替换宝可梦中"
            self.log("info", "捕获后带走：按 A 确认")
            self.press("A", note="带走宝可梦（A 确认）", wait_ms=1200)
        else:
            # 用户实测：这一页「不交换」= 按 B 直接取消，不需要方向键。
            # B 同时也不会选中「替换同行」，最安全。
            self.press("B", note="不换（B 取消）", wait_ms=1200)
        # 之后只看结果：选项消失=过去了；出现“替换哪只”=选错了，立刻停
        end = self._now() + 15
        while self._now() < end:
            self._check()
            if not self._ocr_here("swap_opt", ("替换同行", "继续前进", "维持现状")):
                self.log("see", "替换界面已过去")
                break
            if not swap and self._ocr_here("event_panel", ("要替换", "替换哪只", "换上哪只", "哪只宝可梦")):
                self.last_error = "替换界面里出现了「替换哪只宝可梦」→ 已选错，马上停下，请手动处理"
                self.log("error", self.last_error)
                raise StopRequested
            self._sleep(400)
        else:
            self.last_error = ("确认带走/不带走后替换界面一直没消失；继续下去下一步 A 会确认「替换同行」，"
                               "已停下，请手动处理")
            self.log("error", self.last_error)
            self._dump_frame("swap_fail")
            raise StopRequested
        # 再确认一次：如果已经进了“替换哪只”的队伍页，立刻停（绝不按 A 选人）
        if self._ocr_here("event_panel", ("替换哪只", "换上哪只", "要替换", "哪只宝可梦", "选择宝可梦")):
            self.last_error = "替换流程后出现了队伍选择页 → 可能已误确认，已停下，请手动处理"
            self.log("error", self.last_error)
            self._dump_frame("swap_fail")
            raise StopRequested
        if not swap:
            # 结果对话框：正常是「决定和现在的宝可梦们一起继续前进了！」
            # 如果读到「替换」字样，说明还是选错了 —— 立刻停，让人处理
            end = self._now() + 3.0
            while self._now() < end:
                self._check()
                if self._ocr_here("event_panel", ("替换了", "替换成", "换成了", "已经替换")):
                    self.last_error = "替换结果对话框显示「替换」→ 选错了，已停下，请手动处理"
                    self.log("error", self.last_error)
                    self._dump_frame("swap_fail")
                    raise StopRequested
                if self._ocr_here("event_panel", ("继续前进", "一起继续前进")):
                    self.log("see", "结果对话框确认：维持现状继续前进")
                    break
                self._sleep(250)
        return
    @staticmethod
    def _recover_allowed(err: str) -> bool:
        """只有“卡住/认不出”这类错误才允许自动重启游戏恢复。

        白名单判定：没说清原因的停下、以及闪光/神兽/替换/带走失败，
        一律不恢复（关游戏是不可逆操作，宁可不做）。
        """
        txt = str(err or "").strip()
        if not txt:
            return False                      # 没写原因 = 不猜，不重启
        bad = ("闪光", "铁律", "神兽", "替换", "带走", "误按", "手动", "等你处理")
        if any(w in txt for w in bad):
            return False
        good = ("认不出", "没认出", "没能确认", "没过去", "没等到", "卡住", "卡死",
                "没能打开", "没能把", "没能移", "没打开", "没出现")
        return any(w in txt for w in good)

    def set_boss_exit(self, on: bool) -> None:
        """运行中随时开关「神兽闪 → 退出程序」。"""
        self._boss_exit = bool(on)
        self.log("info", "神兽闪光退出程序：" + ("开" if on else "关（只停止，不退出）"))

    def set_auto_recover(self, on: bool) -> None:
        """运行中随时开关「出错自动重开」。"""
        self._auto_recover = bool(on)
        self.log("info", "出错自动重开游戏：" + ("开" if on else "关"))

    def apply_flow_settings(self, flow: dict[str, Any] | None) -> None:
        """冷启动和每趟开始时应用已保存的开关；缺省仍为自动重开/神兽闪退出开着。"""
        data = flow or {}
        self._auto_recover = bool(data.get("auto_recover", True))
        self._boss_exit = bool(data.get("boss_shiny_exit", True))

    def _recover_game(self, force: bool = False, *, enable_lan: bool | None = None,
                      require_initial: bool = False) -> bool:
        """出错卡死时：HOME → X → A 关闭游戏 → A 打开 → A 选用户 → 进游戏。

        用户实测的键序；每步之间留 5 秒让 Switch 反应。
        恢复成功后先认 21-1 无对话框基准；本地局域网方式必须在该基准上自动完成
        X → 设置 → L+R+左摇杆 → 白框成功 → A/B 回基准，之后才继续后续开房。
        enable_lan=None 读取当前开房方式；调试可显式传 True/False。
        """
        # 不看开关、不看 force：神兽闪安全停止后任何恢复/重试都不能碰游戏。
        if self._safety_stop or self._boss_shiny_hit:
            self.last_error = "已触发神兽安全停手，拒绝执行恢复（包括调试恢复）"
            self.log("warn", "【铁律】已触发神兽安全停手 → 拒绝恢复，不发送任何按键")
            return False
        if not (force or self._auto_recover):
            return False
        want_lan = self._lan_host_mode_enabled() if enable_lan is None else bool(enable_lan)
        must_initial = bool(require_initial or want_lan)
        self.state = f"{self._current_stage_name()}·恢复·重启游戏"
        self.log("warn", "【恢复】卡住了 → HOME 回主界面，关闭游戏后重新打开")
        self.press("HOME", note="恢复：回主界面", wait_ms=5000)
        running = self._ocr_here("home_hint", ("关闭软件", "关闭"))
        if not running:
            self.log("error", "【恢复】按 HOME 后没看到主界面（按键没生效 / 游戏已关闭）→ 停下，不再按 A")
            return False
        if running:
            self.press("X", note="恢复：打开关闭菜单", wait_ms=4000)
            if self._ocr_here("home_close_tip", ("将关闭", "关闭正在运行")):
                self.press("A", note="恢复：选择「关闭」", wait_ms=3000)
                end = self._now() + 30
                while self._now() < end:
                    self._check()
                    if not self._ocr_here("home_closing", ("正在关闭", "关闭")):
                        break
                    self._sleep(500)
                self.log("see", "【恢复】游戏已关闭")
            else:
                self.log("warn", "【恢复】没看到关闭确认框 → 按 B 返回主界面")
                self.press("B", note="恢复：取消", wait_ms=1500)
        else:
            self.log("warn", "【恢复】主界面没看到「关闭软件」→ 游戏可能已关闭，跳过关闭")
        self.press("A", note="恢复：打开上次的游戏", wait_ms=5000)
        if self._ocr_here("user_pick", ("由谁来玩", "游玩软件")):
            self.press("A", note="恢复：确认用户", wait_ms=4000)
        else:
            self.log("warn", "【恢复】没看到选用户页（可能已直接进入）→ 继续等加载")
        end = self._now() + 240
        last_press = 0.0
        saw_initial = False
        while self._now() < end:
            self._check()
            if must_initial and self._lan_initial_visible():
                self.log("see", "【恢复】已识别到21-1初始画面（无任何对话框的基准状态）")
                saw_initial = True
                break
            if self._ocr_here("save_ask", ("要保存", "冒险记录")) or \
                    self._ocr_here("door_menu", ("现在就出发", "现在就要出发", "出发挑战")) or \
                    self._ocr_here("lair_ask", ("哪个宝可梦", "要去找")):
                if must_initial:
                    self.last_error = (
                        "恢复后没有识别到21-1无对话框基准，先看到了洞口/存档页面；"
                        "已停止，不会在未确认的页面按 A 或打开菜单"
                    )
                    self.log("error", self.last_error)
                    self._dump_frame("recover_no_initial21")
                    return False
                self.log("see", "【恢复】完成：已回到洞里，继续跑")
                self.state = f"{self._stage_name(1)}·准备中"
                self._game_restarted = True
                return True
            if self._now() - last_press >= 3.0:
                last_press = self._now()
                self.press("A", note="恢复：等进入游戏", wait_ms=2600)
            self._sleep(200)
        if not saw_initial:
            self.log("error", "【恢复】失败：4 分钟内没进到游戏，已停下")
            return False
        self._game_restarted = True
        self.state = f"{self._stage_name(1)}·准备中"
        if want_lan:
            self.log("info", "【恢复】21-1 已确认：开始自动完成 Switch 本地局域网开启流程")
            if not self._enable_lan_mode_from_initial():
                return False
            self.log("info", "【恢复】本地局域网模式已自动开启，并已回到21-1无对话框基准")
        self.log("see", "【恢复】完成：已回到21-1基准，继续跑")
        return True

    # ---------- 21 系列：从 21-1 基准自动开启 Switch 本地局域网 ----------
    def _lan_host_mode_enabled(self) -> bool:
        """当前是否配置为本地局域网开房；读不到配置按否处理，不凭空开菜单。"""
        try:
            return bool((settings_mod.load().get("host") or {}).get("use_lan"))
        except Exception:  # noqa: BLE001
            return False

    def _lan_initial_visible(self) -> bool:
        """21-1 无任何对话框的基准：洞口模板命中，且下方没有对话框/菜单条。"""
        key, _score = self._hit((LAN_INITIAL_TEMPLATE,))
        if not key:
            return False
        overlay = lan_ui.dialog_overlay_state(self._frame())
        return not bool(overlay.get("present"))

    def _wait_lan_initial(self, timeout: float = LAN_RETURN_TIMEOUT) -> bool:
        deadline = self._now() + float(timeout)
        streak = 0
        while self._now() < deadline:
            self._check()
            if self._lan_initial_visible():
                streak += 1
                if streak >= 2:
                    self.log("see", "识图校验：命中21-1初始基准（无对话框、无白色框）")
                    return True
            else:
                streak = 0
            self._sleep(180)
        return False

    def _wait_menu_state(self, timeout: float = LAN_MENU_TIMEOUT) -> dict[str, Any]:
        """连续两次识别到同一个选中格才返回，避免转场/光标闪烁误判。"""
        deadline = self._now() + float(timeout)
        last: tuple[int, int] | None = None
        while self._now() < deadline:
            self._check()
            st = lan_ui.menu_state(self._frame())
            if st.get("menu"):
                pos = st.get("selected")
                if last is not None and pos == last:
                    return st
                last = pos
            else:
                last = None
            self._sleep(180)
        return {}

    @staticmethod
    def _menu_cell_name(pos: tuple[int, int]) -> str:
        try:
            return str(lan_ui.MENU_NAMES[int(pos[0])][int(pos[1])])
        except (IndexError, TypeError, ValueError):
            return str(pos)

    def _lan_fail(self, message: str, tag: str = "") -> bool:
        self.last_error = str(message)
        self.log("error", self.last_error)
        if tag:
            self._dump_frame(tag)
        return False

    def _move_lan_cursor_to_settings(self, first_state: dict[str, Any] | None = None) -> bool:
        """用每一步重新识图的方式把红底主菜单光标移到右下「设置」。"""
        st = first_state or self._wait_menu_state()
        if not st:
            return self._lan_fail("开启了菜单但没识别到红底十图标主菜单，已停止，不盲按方向键", "lan_menu_miss")
        pos = st.get("selected")
        self.log(
            "see",
            f"识图·主菜单光标在{self._menu_cell_name(pos)} {pos}（该格亮度 "
            f"{st.get('cells', [0] * 10)[pos[0] * 5 + pos[1]]:.1f}，红底占比 {st.get('red_ratio', 0):.2f}）",
        )
        no_wrap = False
        attempts = 0
        same_retry = 0
        while attempts < 16:
            if st.get("settings_selected"):
                self.log(
                    "see",
                    f"识图校验：光标已在右下「设置」，该格由白变暗（亮度 "
                    f"{st.get('cells', [0] * 10)[9]:.1f}），其余九格保持亮色",
                )
                return True
            row, col = st["selected"]
            before = (int(row), int(col))
            if row == 0:
                if col == 0 and not no_wrap:
                    # 参考图 21-3：左上按左直接绕到右上「记录」，再按一次下到「设置」。
                    key = "LEFT"
                elif col < 4:
                    key = "RIGHT"
                elif col == 4:
                    key = "DOWN"
                else:
                    return self._lan_fail(f"主菜单光标位置异常：{before}", "lan_menu_bad_cell")
            else:
                if col < 4:
                    key = "RIGHT"
                elif col > 4:
                    key = "LEFT"
                else:
                    return self._lan_fail(f"主菜单光标位置异常：{before}", "lan_menu_bad_cell")
            self.press(key, note=f"LAN设置光标：{self._menu_cell_name(before)}", wait_ms=320)
            attempts += 1
            nxt = self._wait_menu_state(LAN_MENU_MOVE_TIMEOUT)
            if not nxt:
                return self._lan_fail("移动主菜单光标后没识别到红底菜单，已停止，不继续盲按", "lan_menu_lost")
            after = nxt["selected"]
            if after == before:
                if key == "LEFT" and before == (0, 0) and not no_wrap:
                    no_wrap = True
                    self.log("warn", "左上按左没有绕到右上，改为按右逐格移动并重新识别")
                    st = nxt
                    continue
                same_retry += 1
                if same_retry >= 3:
                    return self._lan_fail(
                        f"按 {key} 后光标仍在{self._menu_cell_name(before)}，已停止，不继续补按", "lan_menu_stuck")
                self.log("warn", f"按 {key} 后光标似乎没动，重新按同一方向一次并再次识图")
                st = nxt
                continue
            same_retry = 0
            self.log(
                "see",
                f"光标移动：{self._menu_cell_name(before)} → {self._menu_cell_name(after)}"
                f"（选中格亮度 {nxt.get('cells', [0] * 10)[after[0] * 5 + after[1]]:.1f}）",
            )
            st = nxt
        return self._lan_fail("移动主菜单光标超过 16 次仍未到达「设置」，已停止", "lan_menu_not_reached")

    def _lan_option_visible(self) -> bool:
        return bool(self._hit((LAN_OPTION_TEMPLATE,))[0])

    def _wait_lan_option(self, timeout: float = LAN_OPTION_TIMEOUT) -> bool:
        deadline = self._now() + float(timeout)
        streak = 0
        while self._now() < deadline:
            self._check()
            if self._lan_option_visible():
                streak += 1
                if streak >= 2:
                    _key, score = self._hit((LAN_OPTION_TEMPLATE,))
                    text = self._ocr_here("lan_option_title", ("OPTION",), force=True)
                    self.log(
                        "see",
                        f"识图校验：OPTION 设置页标题命中（模板 {score:.0f} 分"
                        + (f"，OCR「{text}」" if text else "")
                        + "）",
                    )
                    return True
            else:
                streak = 0
            self._sleep(200)
        return False

    def _lan_progress_now(self) -> bool:
        """21-5：OPTION 下方的“正在开启局域网模式……请稍等片刻。”"""
        return bool(self._ocr_here(
            "lan_progress",
            ("正在开启局域网模式", "请稍等片刻"),
            force=True,
        ))

    def _lan_success_state(self) -> dict[str, Any]:
        """21-6：大面积白色提示 + 成功文本/模板；同时识别“已结束/关闭”的相反提示。"""
        frame = self._frame()
        white = lan_ui.white_panel_ratio(frame)
        out: dict[str, Any] = {"ok": False, "off": False, "white": round(white, 3),
                               "template": 0.0, "raw": ""}
        if white < 0.55:
            return out
        _key, score = self._hit((LAN_SUCCESS_TEMPLATE,))
        out["template"] = round(float(score), 1)
        if score >= self.templates.threshold(LAN_SUCCESS_TEMPLATE):
            out["ok"] = True
            self._last_see["lan_success"] = {"hit": "已切换为局域网模式", "raw": "模板命中"}
            return out
        raw = self._ocr_text("lan_success")
        out["raw"] = raw
        compact = "".join(str(raw or "").split())
        self._last_see["lan_success"] = {"hit": "", "raw": raw}
        pnl = "局域网" in compact
        if pnl and any(w in compact for w in ("结束", "关闭", "禁用", "断开")):
            out["off"] = True
        elif pnl and ("切换" in compact or "开启" in compact):
            out["ok"] = True
        return out

    def press_combo(self, holds, press, lead_ms: int = 180, hold_ms: int = 450,
                    note: str = "") -> None:
        """按住 holds，再叠加 press；走与 press() 相同的安全闸/采集闸/演练闸。"""
        if self._safety_stop or self._boss_shiny_hit:
            raise StopRequested
        self._last_activity = self._now()
        self._check()
        frame_getter = getattr(self, "_frame", None)
        if (getattr(self, "capture", None) is not None
                and callable(frame_getter) and frame_getter() is None):
            self._wait_for_capture_recovery("局域网组合键前没有新鲜画面")
            self._check()
        held = [holds] if isinstance(holds, str) else list(holds)
        pressed = [press] if isinstance(press, str) else list(press)
        label = "+".join(held + pressed)
        if self._single_step:
            self._gate.clear()
            self.state = f"{self._current_stage_name()}·单步等待：{label}"
            while not self._gate.is_set():
                if not self._alive.is_set():
                    raise StopRequested
                time.sleep(0.1)
        self.step_index += 1
        self.last_action = f"按住{'+'.join(held)}→按{'+'.join(pressed)}" + (f"（{note}）" if note else "")
        if self._dry_run:
            self.log("dry", f"[演练] 组合键 {self.last_action}", step=self.step_index)
        else:
            self.pad.hold_combo(held, pressed, lead_ms=lead_ms, hold_ms=hold_ms)
            self.log("act", f"组合键 {self.last_action}", step=self.step_index)
        self._log_action(note or label)

    def _wait_after_lan_toggle(self, timeout: float) -> tuple[str, dict[str, Any]]:
        """等组合键后的反馈：success / progress / off / unknown_white / none。"""
        deadline = self._now() + float(timeout)
        progress_seen = False
        while self._now() < deadline:
            self._check()
            st = self._lan_success_state()
            if st.get("ok"):
                return "success", st
            if st.get("off"):
                return "off", st
            if float(st.get("white", 0.0)) >= 0.55:
                return "unknown_white", st
            if self._lan_progress_now():
                if not progress_seen:
                    self.log("see", "识图校验：命中21-5底部提示「正在开启局域网模式…请稍等片刻」")
                    progress_seen = True
                    self.say("Switch 正在开启局域网模式…")
                # 看到进度后继续等大白色成功框，最多到外层 timeout；不再重按组合键。
            elif progress_seen:
                # 底部进度框可能刚被白色大框覆盖；继续看成功框，短暂空窗不当作失败。
                pass
            self._sleep(420)
        return ("progress" if progress_seen else "none"), {}

    def _return_to_option_after_off(self) -> bool:
        """把“此前已是开启状态、本次把它关闭”的白色提示收掉并回 OPTION。"""
        self.press("A", note="关闭局域网结束提示", wait_ms=600)
        end = self._now() + 8
        while self._now() < end:
            self._check()
            if self._lan_option_visible():
                return True
            st = lan_ui.menu_state(self._frame())
            if st.get("menu"):
                # 21-6 按 A 可能直接回红底主菜单，光标通常仍在「设置」。
                if not st.get("settings_selected"):
                    self.last_error = (
                        "关闭局域网结束提示后，红底主菜单光标不在「设置」；"
                        "拒绝再按 A，避免误进其他菜单"
                    )
                    self.log("error", self.last_error)
                    return False
                self.press("A", note="重新打开设置（光标仍应指向设置）", wait_ms=500)
                if self._wait_lan_option(8):
                    return True
                return False
            self._sleep(220)
        return False

    def _toggle_lan_and_wait_success(self) -> bool:
        """在 OPTION 页按 L+R→LSTICK，并等 21-6 白色成功大框。"""
        for attempt in range(1, 3):
            self.say("按住 L+R 并按下左摇杆，开启局域网模式…")
            self.press_combo(["L", "R"], ["LSTICK"], lead_ms=180, hold_ms=450,
                             note="开启局域网模式")
            state, detail = self._wait_after_lan_toggle(LAN_TOGGLE_FEEDBACK_TIMEOUT)
            if state == "success":
                self.log("see", "识图校验：命中白色大菜单并确认「已切换为局域网模式」")
                self._dump_frame("lan_mode_success")
                return True
            if state == "progress":
                self.log("info", f"已看到开启进度，继续等白色成功提示（最多 {LAN_PROGRESS_TIMEOUT:.0f} 秒）")
                deadline = self._now() + LAN_PROGRESS_TIMEOUT
                while self._now() < deadline:
                    self._check()
                    st = self._lan_success_state()
                    if st.get("ok"):
                        self.log("see", "识图校验：命中白色大菜单并确认「已切换为局域网模式」")
                        self._dump_frame("lan_mode_success")
                        return True
                    if st.get("off"):
                        state, detail = "off", st
                        break
                    if float(st.get("white", 0.0)) >= 0.55:
                        state, detail = "unknown_white", st
                        break
                    self._sleep(450)
                else:
                    return self._lan_fail(
                        "局域网模式开启进度出现但超时未看到白色成功提示；已停止，不重复切换",
                        "lan_success_timeout")
            if state == "off":
                self.log("warn", "识图：白色提示显示局域网模式被结束/关闭，说明按下前已是开启状态")
                if attempt == 1 and self._return_to_option_after_off():
                    self.log("info", "已回到 OPTION，重新发送一次组合键以确保最终为已开启")
                    continue
                return self._lan_fail(
                    "局域网模式被关闭；未能确认重新开启，已停止，不会继续重复切换",
                    "lan_toggled_off")
            if state == "unknown_white":
                raw = str(detail.get("raw") or "")[:80]
                return self._lan_fail(
                    f"组合键后出现白色提示，但未识别为「已切换为局域网模式」（OCR：{raw or '空'}）；"
                    "已停止，不重复按组合键", "lan_unknown_modal")
            # none：没有看到任何开启进度/白框。只有仍在 OPTION 才允许再试一次。
            if attempt == 1 and self._lan_option_visible():
                self.log("warn", "没有看到局域网开启进度或成功框，确认仍在 OPTION 后重试一次组合键")
                self._sleep(600)
                continue
            return self._lan_fail(
                "发送 L+R+按下左摇杆后，既没看到开启进度，也没看到白色成功提示；已停止",
                "lan_toggle_no_feedback")
        return self._lan_fail("局域网模式未能确认开启，已停止", "lan_toggle_failed")

    def _leave_lan_success_to_initial(self) -> bool:
        """成功白框按 A；按实际画面回红底主菜单，再按 B 回 21-1 基准。"""
        self.press("A", note="关闭局域网成功白框", wait_ms=600)
        end = self._now() + 8
        where = ""
        while self._now() < end:
            self._check()
            if self._wait_menu_state(0.5):
                where = "menu"
                break
            if self._lan_option_visible():
                where = "option"
                break
            if self._lan_initial_visible():
                where = "initial"
                break
            self._sleep(180)
        if where == "initial":
            self.log("see", "识图校验：关闭成功提示后已是21-1无白色框初始画面")
            return True
        if where == "option":
            self.log("info", "按 A 后仍在 OPTION；按 B 回红底主菜单，再按 B 回初始画面")
            self.press("B", note="OPTION 返回主菜单", wait_ms=500)
            if not self._wait_menu_state(LAN_MENU_TIMEOUT):
                return self._lan_fail("退出 OPTION 后没识别到红底主菜单，已停止", "lan_back_menu_miss")
            where = "menu"
        if where != "menu":
            return self._lan_fail("关闭局域网成功提示后没识别到主菜单/OPTION，已停止", "lan_after_success_unknown")
        self.press("B", note="红底主菜单返回初始画面", wait_ms=500)
        if not self._wait_lan_initial(LAN_RETURN_TIMEOUT):
            return self._lan_fail("按 B 后没识别到21-1无对话框初始基准，已停止", "lan_return_initial_miss")
        self.log("see", "识图校验：已从红底主菜单回到21-1无白色框初始画面")
        return True

    def _enable_lan_mode_from_initial(self) -> bool:
        """在 21-1 无对话框基准自动完成本地局域网开启并返回基准。

        仅由恢复重启、或调试按钮调用；每一步先识别，绝不按固定次数移动光标，
        也不会打开「图鉴/宝可梦/包包/联盟卡/记录/城镇地图/露营/神秘礼物/VS」。
        """
        if self._safety_stop or self._boss_shiny_hit:
            raise StopRequested
        if self._dry_run:
            self.log("warn", "演练模式不操作 Switch 菜单，也不发送 L+R+左摇杆；跳过开启局域网")
            return False
        if not self._wait_lan_initial(2.0):
            return self._lan_fail("当前不是21-1无对话框初始画面，拒绝按 X/移动菜单", "lan_initial_missing")
        self.log("info", "【21系列】从21-1无对话框基准开始：X → 视觉定位设置 → A → 按住L+R并按左摇杆 → 成功白框 → A/B 回基准")
        self.say("打开游戏主菜单…")
        self.press("X", note="打开主菜单（LAN 流程）", wait_ms=450)
        st = self._wait_menu_state()
        if not st:
            return self._lan_fail("按 X 后没识别到红底十图标主菜单，已停止，不盲按方向键", "lan_menu_open_miss")
        if not self._move_lan_cursor_to_settings(st):
            return False
        self.say("光标已到「设置」，按 A 进入…")
        self.press("A", note="进入设置（光标已确认在设置）", wait_ms=450)
        if not self._wait_lan_option():
            return self._lan_fail("按 A 后没识别到 OPTION 设置页，可能进入了别的菜单；已停止", "lan_option_miss")
        if not self._toggle_lan_and_wait_success():
            return False
        if not self._leave_lan_success_to_initial():
            return False
        self.log("info", "【21系列】本地局域网模式已开启，并已回到21-1无白色框基准")
        return True

    def _force_restart_game_to_initial(self, timeout: float = 240.0) -> bool:
        """调试专用：不识别当前页面，直接执行固定重开键序，再等 21-1 基准。

        旧恢复流程按 HOME 后要用 OCR 确认“关闭软件”；这只是给自动化恢复做的
        保护，不该成为调试的启动门槛。调试时按 HOME（补按一次防漏接）、X 打开
        关闭菜单、A 关闭游戏，等游戏退干净后 A 重新打开，再按游戏节奏进入。
        只有最后“有没有回到可操作的 21-1”才用画面校验，失败时给出准确原因。
        """
        if self._safety_stop or self._boss_shiny_hit:
            self.last_error = "已触发神兽安全停手，拒绝执行强制重开"
            self.log("warn", f"【铁律】{self.last_error}")
            return False
        self.state = "调试·退出到桌面"
        self.phase = "调试"
        self.last_error = ""
        self.log(
            "info",
            "【强制重开】不依赖当前页面识别：HOME（退出游戏到桌面）→ X（打开关闭菜单）"
            "→ A（选择关闭游戏）→ 等游戏完全退出 → A（重新打开游戏）"
            "→ 进入游戏直到21-1最初画面 → 按 X 进入后续步骤",
        )
        self.say("调试：按 HOME 退出游戏到桌面…")
        self.press("HOME", note="强制重开：退出游戏到桌面", wait_ms=2500, hold_ms=180)
        self.state = "调试·关闭游戏"
        self.say("调试：按 X 打开关闭菜单，再按 A 关闭游戏…")
        self.press("X", note="强制重开：打开关闭菜单", wait_ms=1800, hold_ms=120)
        self.press("A", note="强制重开：选择关闭游戏", wait_ms=8000, hold_ms=120)
        self.log("info", "【强制重开】已按 A 关闭游戏并等待 8 秒让游戏完全退出；下一步重新打开")
        self.state = "调试·重新打开游戏"
        self.say("调试：游戏已退出，按 A 重新打开游戏…")
        self.press("A", note="强制重开：重新打开游戏", wait_ms=2500, hold_ms=120)

        self.state = "调试·进入游戏到最初画面"
        self.say("调试：已重新打开游戏，进入直到最初画面（21-1）…")
        end = self._now() + float(timeout)
        last_press = self._now()
        while self._now() < end:
            self._check()
            if self._lan_initial_visible():
                self.log("see", "【强制重开】已识别到21-1无对话框初始画面")
                self.say("调试：已进入最初画面；下一步按 X 进入后续步骤")
                self._game_restarted = True
                self.state = f"{self._stage_name(1)}·准备中"
                return True
            if self._ocr_here("user_pick", ("由谁来玩", "游玩软件")):
                self.press("A", note="强制重开：确认用户", wait_ms=2600)
                last_press = self._now()
                continue
            if self._now() - last_press >= 3.0:
                self.press("A", note="强制重开：进入游戏", wait_ms=2600)
                last_press = self._now()
            self._sleep(200)
        self.last_error = (
            "已执行强制重开（HOME×2→X→A 关闭→A 打开），但 4 分钟内没识别到"
            "21-1 无对话框初始画面；已停止，请检查游戏是否真的重新打开"
        )
        self.log("error", self.last_error)
        self._dump_frame("force_restart_initial_miss")
        return False

    def debug_restart_enable_lan_and_enter_match(self) -> bool:
        """调试：无视当前页面，直接退出重开→21-1→开启局域网→进匹配页（不选挑战）。"""
        if self._safety_stop or self._boss_shiny_hit:
            self.last_error = "已触发神兽安全停手，拒绝执行调试重开/局域网流程"
            self.log("warn", f"【铁律】{self.last_error}")
            return False
        self.last_error = ""
        self._game_restarted = False
        self.state = "调试·退出重开并开启局域网"
        self.phase = "调试"
        self.log("info", "【调试】开始：不识别当前页面，直接 HOME→X→A 关闭游戏→A 重开→等21-1→自动开启局域网→返回21-1→进入匹配页（不点大家一起挑战）")
        if not self._force_restart_game_to_initial():
            if not self.last_error:
                self.last_error = "强制重开失败：没有回到21-1初始画面"
            self.log("error", f"【调试】失败：{self.last_error}")
            return False
        self.log("info", "【调试】强制重开已完成并识别到21-1；开始自动开启局域网")
        self.state = "调试·按X进入菜单并开启局域网"
        self.say("调试：已到最初画面，按 X 进入菜单并开启局域网…")
        if not self._enable_lan_mode_from_initial():
            if not self.last_error:
                self.last_error = "强制重开已到21-1，但自动开启局域网失败"
            self.log("error", f"【调试】{self.last_error}")
            return False
        self.log("info", "【调试】局域网已开启且已回到21-1；继续按 A 推进对话到匹配页，绝不点击挑战方式")
        ok = self._stage_enter_lair()
        if not ok:
            if not self.last_error:
                self.last_error = "调试已开启局域网，但没能进入极巨大冒险匹配页"
            self.log("error", f"【调试】{self.last_error}")
            return False
        self.log("info", "【调试】完成：已到极巨大冒险匹配页；按约定没有点击「大家一起挑战」")
        return True

    def _stage_restart(self, timeout: float = 90.0) -> bool:
        """⑧ 收尾：把结算后的画面一路推进到洞口「现在就出发」。

        timeout=0：不做反应模式，只等玩家自己按到洞口（一个键都不按）。
        timeout>0：自动推进——报酬页按「下一步」、洞口记录/「辛苦了」按 A，
        直到看见「现在就出发」为止；中途认不出就停下存图，绝不在未知页面乱按。

        2026-12-05e：以前这里只“等”不按，25 秒等不到就交给下一轮，
        于是新一趟在报酬页/记录页上盲按 A，看起来就是“结尾收不干净”。
        """
        if self._safety_stop or self._boss_shiny_hit:
            self.log("warn", "【铁律】已触发神兽安全停手 → 不执行收尾按键")
            return False
        self.state = "最终段·收尾·回洞口"
        self.phase = "收尾"
        self.step = 4
        driving = bool(timeout)
        self.log("info", "【⑧ 收尾】" + ("约 1 秒按一次 A，直到「要保存 / 不指定 / 现在就出发」"
                                        if driving else "等你操作到洞口（不按键）"))
        presses = 0
        leave_tries = 0
        rot = 0
        unknown = 0
        last_tok = -1
        deadline = self._now() + max(1.0, float(timeout)) if driving else 0.0
        while True:
            self._check()
            if self._safety_stop or self._boss_shiny_hit:
                # 收尾中途可能由落位校验触发安全停手：立即退出循环，后续按键/OCR 都不再做。
                raise StopRequested
            # ① 洞口 / 目标列表 / 存档询问：这三个是“下一轮”的锚点，必须最先查
            if self._hit(("现在就出发",))[0] or self._ocr_here(
                    "door_menu", ("现在就出发", "现在就要出发", "出发挑战")):
                self.log("see", "看到「现在就出发」→ 收尾完成，交给进洞阶段")
                self.state = f"{self._stage_name(1)}·准备中"
                return True
            if self._ocr_here("target_menu", ("不指定",), auto_invert=True) or \
                    self._ocr_here("lair_ask", ("哪个宝可梦", "要去找")):
                self.log("see", "")
                self.state = f"{self._stage_name(1)}·准备中"
                return True
            if self._ocr_here("save_ask", ("要保存", "冒险记录")):
                self.log("see", "存档询问 → 按 A 保存")
                self.press("A", note="保存记录", wait_ms=1000)
                continue

            # 收尾时如果发现还在战斗/替换页：绝不盲按 A（会开招式菜单 / 选人）
            if self._hit(("战斗",))[0] or self._ocr_here("battle_escape", ("逃走",)):
                self.last_error = "收尾时发现还在战斗中，已停下（避免乱按；请用「继续刷」接上）"
                self.log("error", self.last_error)
                self._dump_frame("restart_in_battle")
                return False
            if self._ocr_here("swap_opt", ("替换同行", "继续前进", "维持现状")):
                self.last_error = "收尾时发现还在替换界面，已停下（避免误换/误带走）"
                self.log("error", self.last_error)
                self._dump_frame("restart_in_swap")
                return False

            # 先认锚点，再检查超时：最后一秒刚好推进到洞口时不能误报失败。
            if driving and self._now() > deadline:
                self.last_error = f"收尾超过 {timeout:.0f} 秒还没到洞口，已停下（避免无限按 A）"
                self.log("error", self.last_error)
                self._dump_frame("restart_timeout")
                return False

            if not driving:
                if self._ocr_here("event_panel", ("辛苦了", "请务必再来", "再来协助")):
                    self.log("see", "识别到「辛苦了」→ 等你按 A 回洞口")
                self._sleep(400)
                continue

            # ② 过场气泡 / 报酬页：用户确认这两屏可以直接按 A，每轮都查、命中就按
            if self._ocr_here("dialog_l1", self._LEAVE_BUBBLE_L1) or \
                    self._ocr_here("dialog_l2", self._LEAVE_BUBBLE_L2):
                self.log("see", "结算过场气泡 → 按 A 推进")
                self.press("A", note="推进过场气泡", wait_ms=1000)
                if self._settle_menu_open():
                    self.log("warn", "按 A 打开了宝可梦菜单 → B 取消")
                    self.press("B", note="取消菜单", wait_ms=500)
                continue
            if self._ocr_here("reward_title", ("获得了报酬", "极矿石")) or \
                    self._ocr_here("reward_next", ("下一步",)):
                self.log("see", "报酬页 → 按 A（下一步）")
                self.press("A", note="报酬页下一步", wait_ms=1000)
                continue
            # 其余画面（洞口记录 / 对话）每轮轮换查一个
            kind = ("dialog", "dialog2")[rot % 2]
            rot += 1
            if kind == "dialog":
                if self._ocr_here("door_record", ("写下了记录", "完好地写下")):
                    self.log("see", "收尾推进（record）→ 按 A")
                    self.press("A", note="收尾推进", wait_ms=1000)
                    continue
                txt = self._dialog_text()
                if txt:
                    self.log("see", f"收尾推进（dialog）→ 按 A")
                    self.press("A", note="收尾推进", wait_ms=1000)
                    continue

            # ③ 认出「要带回去的宝可梦是…没错吧？」（是/否）：按 B 选「否」，再走退出
            if self._ocr_here("event_panel", ("没错吧", "要带回去的宝可梦")):
                self.log("warn", "结算页停在「要带回去…没错吧」→ 按 B 选「否」，然后不带回退出")
                self.press("B", note="选「否」（不带回）", wait_ms=800)
                self.press("B", note="退出结算", wait_ms=700)
                if self._await(self._leave_ask_here, 2.0):
                    self.press("A", note="确认不带回", wait_ms=900)
                continue

            # ④ 没认出锚点：列表还挂着就先「不带走」退出，再继续收尾
            #    （战斗失败后游戏会停在“捉到宝可梦了”列表，以前这里只等不按 → 永远卡住）
            if self._settle_list_here():
                if leave_tries >= 3:
                    self.last_error = "收尾时一直退不出结算列表，已停下"
                    self.log("error", self.last_error)
                    self._dump_frame("restart_fail")
                    return False
                leave_tries += 1
                self.log("warn", f"收尾时还停在结算列表 → 战斗失败，不检查闪光，直接「不带走」退出（第 {leave_tries} 次）")
                try:
                    left = self._leave_settle()
                except StopRequested:
                    raise
                except Exception:  # noqa: BLE001
                    left = False
                if left:
                    self.log("see", "结算列表已退出，继续收尾")
                    leave_tries = 0
                continue
            if self._frame_tok == last_tok:
                unknown += 1
            else:
                unknown = 0
                last_tok = self._frame_tok
            if unknown >= 10:
                self.log("warn", "收尾：连续按 A 画面都不动（10 次）→ 停下存图")
                self._dump_frame("restart_fail")
                return False
            self.log("see", "收尾推进（未识别画面）→ 按 A")
            self.press("A", note="收尾推进", wait_ms=900)
            continue

    def _ocr_text(self, roi_key: str) -> str:
        frame = self._frame()
        if frame is None:
            return ""
        info = self.ocr.probe(frame, ROI[roi_key], ())
        return str(info.get("raw") or "")

    def _detail_name(self) -> str:
        return _dlg_norm(self._ocr_text("detail_name"))

    def _detail_shiny(self) -> bool:
        return bool(self._hit(("闪光",))[0])

    def _settle_menu_sel(self) -> int | None:
        """结算菜单里当前高亮第几项：1=选择 2=查看能力 3=取消（认不出返回 None）。"""
        return self._menu_selected(((444, 495), (513, 562), (578, 627)),
                                   x0=1400, x1=1760)

    def _settle_list_sel(self) -> int | None:
        """看「选1只」列表里当前高亮第几行：高亮行是黑色，按亮度找。

        列表从固定顶部开始排，不随捕获只数上下居中：实测 1 只的真帧高亮行
        中心就是 y≈412；4 只时依次为 412/517/622/727，行距 105。
        旧实现按 (4-n)*52 平移，抓到 2 只时把「神兽 #2」误读成「普通 #1」，
        于是没有按 UP 移开光标。这里按真实固定行心读取，且高亮必须明显更暗。
        """
        frame = self._frame()
        if frame is None:
            return None
        fh, fw = frame.shape[:2]
        kx, ky = fw / 1920.0, fh / 1080.0
        n = max(1, len(self._trip_catches) or 4)
        first = 412
        centers = [first + i * 105 for i in range(n)]
        means = []
        for cy in centers:
            roi = frame[int((cy - 28) * ky):int((cy + 29) * ky), int(1180 * kx):int(1400 * kx)]
            if roi.size == 0:
                means.append(255.0)
                continue
            means.append(float(roi.mean()))
        order = sorted(range(len(means)), key=lambda i: means[i])
        best = order[0]
        # 真帧：黑色高亮行均值约 40~60；粉色背景/未选中行约 115 以上。
        if means[best] < 95 and (len(means) == 1 or means[order[1]] - means[best] > 30):
            return best + 1
        return None

    # 「不带宝可梦回去了，你确定吗？」确认框：黑底横条，横跨列表中下部。
    # 2026-12-05 实跑修正：原来的 (200,750,1000,130) 整块在确认框**上方**，
    # 实测真帧暗比例只有 0.125 → 永远认不出，程序连按 3 次 B 都不敢按 A。
    # 真帧 leave_fail_074515.jpg 量出：黑对话框在 x=480..1440, y=865..1005，
    # 暗比例 0.94；列表页这块是粉色/白色，区分度足够。
    _LEAVE_ASK_BOX = (480, 865, 960, 140)

    def _leave_ask_here(self) -> bool:
        """「不带宝可梦回去了，你确定吗？」确认框在不在。

        三步判据（快→慢）：
          ① 像素快筛（几毫秒）：底部对话框那条带必须变黑（真帧 0.94）。
          ② 结算标题还得在：离开结算后的黑屏同样是大片黑，但那时标题已经没了。
          ③ OCR 确认文字：彻底排除「粉色背景 + 别的黑块」误判（0.6s，但只在
             前两步命中后才走，一轮里绝大多数时候在第①步就返回了）。
        """
        frame = self._frame()
        if frame is None:
            return False
        fh, fw = frame.shape[:2]
        kx, ky = fw / 1920.0, fh / 1080.0
        x, y, w, h = self._LEAVE_ASK_BOX
        roi = frame[int(y * ky):int((y + h) * ky), int(x * kx):int((x + w) * kx)]
        if roi.size == 0:
            return False
        try:
            gray = roi.mean(axis=2)
        except Exception:  # noqa: BLE001
            return False
        if float((gray < 100).mean()) <= 0.45:
            return False
        if not self._settle_list_here():
            return False
        return bool(self._ocr_here("event_panel",
                                   ("不带宝可梦回去了", "你确定吗", "确定吗")))

    # 2026-12-05 二次修正：A 确认「不带回」之后，游戏依次经过三屏（参考图 17-10/11/13）：
    #   ① 气泡「之前租用的宝可梦都交给了研究员！」压在结算列表上（标题还在，动画未完）
    #   ② 「获得了报酬！」页 + 黑底「下一步」按钮（列表已消失）
    #   ③ 洞口研究员「玩家昵称 / 完好地写下了记录。」
    # 旧代码只认①、且只等 2.5 秒，超时就在仍挂着列表的过场页又按一次 B ——
    # 那一下会滚列表甚至打开菜单，于是「停在老页面」。现在三屏任一命中即收手。
    _LEAVE_BUBBLE_L1 = ("之前租用的宝可梦", "把没选上的宝可梦", "租用的宝可梦")
    _LEAVE_BUBBLE_L2 = ("交给了研究员", "都交给了研究员", "研究员")
    _REWARD_WORDS = ("获得了报酬", "极矿石")
    _RECORD_WORDS = ("写下了记录", "完好地写下")

    def _settle_leave_done(self) -> bool:
        """A 确认「不带回」后是否已进入离开流程——三屏里认出任意一屏即成功。

        全部只读画面，一个键都不按。①最快（气泡常压在列表上），
        ②报酬页说明列表已经真的走了，③洞口记录说明已经回到下一轮入口。
        """
        # ① 过场气泡：此时标题/列表可能还在，绝不能按 B
        if self._ocr_here("dialog_l1", self._LEAVE_BUBBLE_L1) or \
                self._ocr_here("dialog_l2", self._LEAVE_BUBBLE_L2):
            return True
        # ② 报酬页（顶部「获得了报酬！」/「下一步」按钮）
        if self._ocr_here("reward_title", self._REWARD_WORDS) or \
                self._ocr_here("reward_next", ("下一步",)):
            return True
        # ③ 洞口研究员已经写完记录
        if self._ocr_here("door_record", self._RECORD_WORDS):
            return True
        # ④ 兜底：标题和列表同时不在了（换分辨率/字体也能收手）
        if not self._settle_list_here() and not self._settle_menu_open():
            return True
        return False

    def _leave_settle(self, boss_only: bool = False) -> bool:
        """不带走，退出结算。游戏里的键序就是 **B → 弹「是/否」→ A 选「是」**。

        2026-12-05 重写：
          · 不带走前由 _ensure_ordinary_leave_target() 确认并移动到普通宝可梦；
            只有本趟仅捕获神兽一只时例外。不能假设遍历结束时光标一定不在神兽上。
          · A 只在确认框真的出现后才按。B 要是没弹出确认框，A 会打开宝可梦菜单，
            菜单里再按 A 就是「选择带走」——这是误带走的主因，必须守住。
          · 确认框判据见 _leave_ask_here（ROI 已修正 + OCR 兜底）。

        2026-12-05 二次修正（v20261205d）：A 之后只等画面最长 12 秒，
        用 OCR 认「过场气泡 / 报酬页 / 洞口记录」三屏，任一命中就返回成功；
        不再因为 2.5 秒没认出来就按 B（那会把过场页的列表滚乱，甚至打开菜单）。
        """
        if self._safety_stop or self._boss_shiny_hit:
            self.log("warn", "【铁律】已触发神兽安全停手 → 不执行结算退出按键")
            return False
        # 上一阶段可能把确认框留在了屏幕上：先 B 取消回列表，从头走一遍
        for _ in range(2):
            if not self._leave_ask_here():
                break
            self.log("see", "已有「不带宝可梦」确认框 → 先按 B 取消")
            self.press("B", note="取消确认框", wait_ms=600)
        for attempt in range(2):
            # 每次尝试 B/A 前都重新确认落在普通宝可梦上（只有仅捕获神兽一只例外）。
            if not self._ensure_ordinary_leave_target():
                return False
            self._timing_finish("leave")
            self.press("B", note="不带走（退出）", wait_ms=700)
            if self._settle_menu_open():
                self.log("error", "B 打开的是宝可梦菜单 → B 取消，绝不按 A")
                self.press("B", note="取消菜单", wait_ms=500)
                return False
            if not self._await(self._leave_ask_here, 2.0):
                self.log("warn", f"没等到「确定吗」确认框（第 {attempt + 1} 次）→ 不按 A")
                continue
            if boss_only:
                # 单只神兽：确认框必须连续两次都能认到，才允许按 A。
                # 列表上绝不按 A；这里只按确认框上的“是”。
                self._sleep(150)
                if not self._leave_ask_here():
                    self.log("warn", "单只神兽：确认框第二次识别消失 → 不按 A，重新 B")
                    continue
                self.log("see", "单只神兽：确认框二次识别通过 → A 选「是」，不带回")
            else:
                self.log("see", "确认框已出现 → 按 A 选「是」，不带回")
            self.press("A", note="确认「是」（不带回）", wait_ms=250)
            # A 之后只等、只认画面，绝不按 B。动画 + 采集延迟可能到 5~8 秒，
            # 给足 12 秒；每 150ms 试一次三屏判据，认到立刻收手（v20261205d）。
            if self._await(self._settle_leave_done, 12.0):
                self.log("info", "已认出退出后的画面（过场气泡/报酬页/洞口记录）→ 退出成功，不再按键")
                return True
            # 只有确认框**重新出现**才说明 A 没生效，才允许 B 取消后重试一次
            if self._leave_ask_here():
                self.log("warn", f"A 之后「确定吗」还在（第 {attempt + 1} 次）→ B 取消后重试")
                self.press("B", note="取消确认框", wait_ms=600)
                continue
            # 列表还挂着、三屏都没认出来：停下存图，一个键都不补
            self._dump_frame("leave_fail")
            self.log("error", "A 之后既没认出过场/报酬页/洞口记录，也没看到确认框 → 为安全停下，不按键")
            return False
        self._dump_frame("leave_fail")
        return False

    def _wait_stable_leave_sel(self, timeout: float = 2.0,
                               avoid: int = 0) -> int | None:
        """等结算列表的高亮稳定落在某一项；avoid>0 时排除该项。"""
        end = self._now() + timeout
        last: int | None = None
        streak = 0
        while self._now() < end:
            self._check()
            cur = self._settle_list_sel()
            if cur is not None and cur != avoid:
                if cur == last:
                    streak += 1
                else:
                    last, streak = cur, 1
                if streak >= 2:
                    return cur
            else:
                last, streak = None, 0
            self._sleep(120)
        return None

    def _cursor_restart_allowed(self, n: int, boss_idx: int) -> bool:
        """仅「多只 + 神兽完整查过且未闪 + 当前没有安全锁」时允许退出重进恢复。"""
        return bool(n > 1 and boss_idx > 0
                    and getattr(self, "_shiny_check_clear", False)
                    and not self._boss_shiny_hit and not self._safety_stop)

    def _cursor_leave_failed(self, n: int, boss_idx: int, message: str) -> bool:
        """光标没移到普通宝可梦：神兽已确认未闪则重进游戏，否则仍按安全停手处理。"""
        self.last_error = message
        if self._cursor_restart_allowed(n, boss_idx):
            # 不补按 B/A，也不把神兽留在无法收尾的列表里干等：退出游戏重进后重新刷。
            self._settle_cursor_retry = True
            self.log("warn", message + "；神兽已完整检查并确认未闪 → 不补按 B／A，退出游戏重新进入后继续刷")
        else:
            self._safety_stop = True
            self.log("error", message)
        return False

    def _ensure_ordinary_leave_target(self) -> bool:
        """不带走前把高亮移到普通宝可梦；无法确认已离开神兽就安全停下。

        只有本趟仅捕获神兽一只时，才允许在这唯一一项上做“不带回”退出；
        只要还有普通宝可梦，就不在神兽上执行 B/A 等后续结算操作。
        """
        n = len(self._trip_catches)
        boss_idx = n if n and bool((self._trip_catches[-1] or {}).get("boss")) else 0
        if n <= 1 or not boss_idx:
            return True
        on_list = self._settle_list_here() and \
            not self._ocr_here("summary_panel", ("名字", "初训家", "ID"))
        if not on_list:
            return self._cursor_leave_failed(
                n, boss_idx, "准备不带走时不在结算列表，无法确认光标已离开神兽")
        sel = self._wait_stable_leave_sel(2.0)
        if sel is None or sel < 1 or sel > n:
            return self._cursor_leave_failed(
                n, boss_idx, "无法确认结算光标在哪一只，为避免在神兽上继续操作")
        if sel < boss_idx:
            self.log("see", f"不带走前已确认：结算光标在普通宝可梦 #{sel}，不在神兽上")
            return True
        # 高亮在神兽上：只按一次方向键移向上一条（普通宝可梦），不碰 A。
        self.log("info", f"不带走前光标在神兽 #{boss_idx} → 先移到普通宝可梦")
        self.press("UP", note="把结算光标从神兽移到普通宝可梦")
        moved = self._wait_stable_leave_sel(2.5, avoid=boss_idx)
        if moved is not None and 1 <= moved < boss_idx:
            self.log("see", f"已确认结算光标移到普通宝可梦 #{moved}，再执行不带走")
            return True
        self._cursor_leave_failed(
            n, boss_idx, "把结算光标移离神兽后未能确认落在普通宝可梦上")
        self._dump_frame("leave_target_fail")
        return False

    def _cap_sel(self) -> int | None:
        """捕捉页高亮：1=捕捉 2=不捕捉（认不出返回 None）。"""
        return self._menu_selected(((895, 980), (985, 1045)),
                                   x0=1520, x1=1890)

    def _cap_pixels(self):
        """「捕捉 / 不捕捉」选项区域的缩略像素（确认 ↓ 真的把高亮移到了「不捕捉」）。"""
        frame = self._frame()
        if frame is None:
            return None
        fh, fw = frame.shape[:2]
        kx, ky = fw / 1920.0, fh / 1080.0
        roi = frame[int(875 * ky):int(1045 * ky), int(1490 * kx):int(1905 * kx)]
        if roi.size == 0:
            return None
        return roi[::4, ::4].astype(np.int16)

    def _swap_sel(self) -> int | None:
        """替换页高亮：1=我想替换同行 2=维持现状继续前进（认不出返回 None）。"""
        return self._menu_selected(((835, 905), (912, 988)),
                                   x0=1060, x1=1730)

    def _swap_pixels(self):
        """替换界面选项区域的缩略像素（用来确认按 ↓ 之后高亮真的移动了）。"""
        frame = self._frame()
        if frame is None:
            return None
        fh, fw = frame.shape[:2]
        kx, ky = fw / 1920.0, fh / 1080.0
        roi = frame[int(790 * ky):int(1010 * ky), int(1040 * kx):int(1740 * kx)]
        if roi.size == 0:
            return None
        return roi[::4, ::4].astype(np.int16)

    def _swap_selected(self) -> str:
        """替换界面当前高亮哪一项：replace=我想替换同行 / keep=维持现状继续前进 / ""=看不出。

        高亮行是黑色胶囊（实测均值 ~58），另一行是白色（~224）。
        直接扫整块区域找黑色横条，不依赖固定行位置。
        """
        frame = self._frame()
        if frame is None:
            return ""
        fh, fw = frame.shape[:2]
        kx, ky = fw / 1920.0, fh / 1080.0
        x0, x1 = int(1120 * kx), int(1700 * kx)
        y0, y1 = int(770 * ky), int(1010 * ky)
        roi = frame[y0:y1, x0:x1]
        if roi.size == 0:
            return ""
        try:
            import cv2
            gray = cv2.cvtColor(roi, cv2.COLOR_BGR2GRAY)
        except Exception:  # noqa: BLE001
            gray = roi.mean(axis=2)
        means = gray.mean(axis=1)
        dark = means < 135.0
        runs = []
        start = None
        for i, d in enumerate(dark):
            if d and start is None:
                start = i
            elif not d and start is not None:
                runs.append((start, i))
                start = None
        if start is not None:
            runs.append((start, len(dark)))
        best = None
        min_h, max_h = int(30 * ky), int(120 * ky)
        for a, b in runs:
            h = b - a
            if h < min_h or h > max_h:
                continue
            score = float(means[a:b].mean())
            if best is None or score < best[0]:
                best = (score, a, b)
        if not best:
            return ""
        score, a, b = best
        if score > 135.0:
            return ""
        center_y = 770 + (a + b) / 2.0 / ky
        return "replace" if center_y < 905 else "keep"

    def _settle_menu_open(self) -> bool:
        return bool(self._ocr_here("settle_menu", ("查看能力", "选择", "取消")))

    def _settle_list_here(self) -> bool:
        """「选1只」列表在不在。

        模板先判：整帧匹配只要 ~5ms，结算列表帧实测 94 分、其它帧 ≤28。
        不命中再走 OCR 兜底（~0.6s），保证换了分辨率/亮度也不至于漏判。
        """
        if self._hit(("捉到",))[0]:
            return True
        return bool(self._ocr_here("settle_title",
                                   ("选1只", "捉到宝可梦", "带回去的宝可梦")))

    def _record_shiny(self, name: str, image: str = "", boss: bool = False,
                      idx: int = 0) -> None:
        """把闪光记录写到 shiny_records.json；图片丢失时仍保留名字和日期。"""
        try:
            base = paths.data_dir()
            base.mkdir(parents=True, exist_ok=True)
            target = base / "shiny_records.json"
            rows: list[dict[str, Any]] = []
            if target.is_file():
                try:
                    data = json.loads(target.read_text(encoding="utf-8"))
                    if isinstance(data, dict):
                        rows = [x for x in (data.get("items") or []) if isinstance(x, dict)]
                    elif isinstance(data, list):
                        rows = [x for x in data if isinstance(x, dict)]
                except (OSError, ValueError):
                    rows = []
            mon = str((self.profile or {}).get("name") or "").strip()
            now = self._now()
            rel = ""
            if image:
                try:
                    rel = Path(image).resolve().relative_to(paths.captures_dir().resolve()).as_posix()
                except (OSError, ValueError):
                    rel = ""
            item = {
                "name": str(name or "").strip() or "未识别",
                "mon": mon,
                "boss": bool(boss),
                "time": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now)),
                "mtime": int(now),
                "image": rel,
                "index": int(idx or 0),
            }
            # 同一张图重复记录时合并，避免 _save_shiny_shot 的两次记录产生重复行
            if rel:
                old = next((x for x in reversed(rows) if x.get("image") == rel), None)
                if old is not None:
                    old.update(item)
                else:
                    rows.append(item)
            else:
                rows.append(item)
            rows = rows[-2000:]
            tmp = target.with_suffix(".json.tmp")
            tmp.write_text(json.dumps({"version": 1, "items": rows},
                                      ensure_ascii=False, indent=2), encoding="utf-8")
            os.replace(tmp, target)
        except Exception as exc:  # noqa: BLE001
            try:
                self.log("warn", f"闪光记录写入失败：{exc}")
            except Exception:
                pass

    def _save_shiny_shot(self, idx: int, name: str = "", boss: bool = False) -> str:
        """识别到闪光时存一张图，并无论图片是否保存成功都记录名字/日期。"""
        display_name = str(name or "").strip()
        frame = self._frame()
        if frame is None:
            self._record_shiny(display_name, "", boss=boss, idx=idx)
            return ""
        try:
            import cv2
            import re as _re
            # 按“正在刷的神兽”分类（用户要求）：一次刷闪的所有截图都进同一只神兽的文件夹。
            # 遇到的具体宝可梦名字放进文件名，方便区分是哪一只闪。
            who = _re.sub(r'[\\/:*?"<>|]', "_", str((self.profile or {}).get("name") or "")).strip()[:20]
            if not who:
                who = _re.sub(r'[\\/:*?"<>|]', "_", display_name).strip()[:20]
            out_dir = paths.captures_dir() / (who or "其他")
            out_dir.mkdir(parents=True, exist_ok=True)
            tag = _re.sub(r"\s*(LV|Lv|lv)\.?$", "", display_name).strip()
            tag = _re.sub(r'[\\/:*?"<>|]', "_", tag)[:12]
            file_name = f"shiny_{time.strftime('%Y%m%d_%H%M%S')}_{tag + '_' if tag else ''}i{idx}.jpg"
            ok, buf = cv2.imencode(".jpg", frame, [int(cv2.IMWRITE_JPEG_QUALITY), 90])
            if not ok:
                self._record_shiny(display_name, "", boss=boss, idx=idx)
                return ""
            path = out_dir / file_name
            path.write_bytes(buf.tobytes())
            self._record_shiny(display_name, str(path), boss=boss, idx=idx)
            self.log("warn", f"★ 闪光截图已保存：data/captures/{who}/{file_name}")
            return str(path)
        except Exception:  # noqa: BLE001
            self._record_shiny(display_name, "", boss=boss, idx=idx)
            return ""

    def _save_boss_judge_shot(self, idx: int, name: str = "") -> str:
        """到达神兽判定详情页时保存整页图；无论判定结果如何都存，绝不修改判定和按键。"""
        if not getattr(self, "_boss_judge_shot", False):
            return ""
        try:
            import cv2
            import re as _re
            frame = self._frame()
            if frame is None:
                self.log("warn", "神兽判定截图未保存：当前没有可用画面")
                return ""
            who = _re.sub(r'[\\/:*?"<>|]', "_", str((self.profile or {}).get("name") or name or "其他")).strip()[:24] or "其他"
            out_dir = paths.boss_judge_dir() / who
            out_dir.mkdir(parents=True, exist_ok=True)
            tag = _re.sub(r"\s*(LV|Lv|lv)\.?$", "", str(name or "")).strip()
            tag = _re.sub(r'[\\/:*?"<>|]', "_", tag)[:16]
            # 毫秒 + 进程内递增序号 + 趟次 + 序号避免同一秒内重试覆盖；与真实闪光证据 captures/ 分目录保存。
            self._judge_shot_seq = int(getattr(self, "_judge_shot_seq", 0)) + 1
            file_name = (f"judge_{time.strftime('%Y%m%d_%H%M%S')}_{int(self._now() * 1000) % 1000:03d}"
                         f"_{self._judge_shot_seq:04d}_t{self.trips + 1:04d}_i{idx}{'_' + tag if tag else ''}.jpg")
            ok, buf = cv2.imencode(".jpg", frame, [int(cv2.IMWRITE_JPEG_QUALITY), 95])
            if not ok:
                self.log("warn", "神兽判定截图编码失败")
                return ""
            path = out_dir / file_name
            path.write_bytes(buf.tobytes())
            self.log("info", f"神兽判定截图已保存：data/boss_judge/{who}/{file_name}")
            return str(path)
        except Exception as exc:  # noqa: BLE001 - 截图失败绝不能影响验闪/停手
            self.log("warn", f"神兽判定截图保存失败：{exc}")
            return ""

    def _dump_frame(self, tag: str) -> None:
        """把当前帧存到 logs，识别失败时用来回看。"""
        try:
            frame = self._frame()
            if frame is None:
                return
            import cv2
            path = paths.logs_dir() / f"{tag}_{time.strftime('%H%M%S')}.jpg"
            ok, buf = cv2.imencode(".jpg", frame, [int(cv2.IMWRITE_JPEG_QUALITY), 80])
            if ok:
                path.write_bytes(buf.tobytes())
                self.log("info", f"已存排查图：{path.name}")
        except Exception:  # noqa: BLE001
            pass

    def _menu_pixels(self):
        frame = self._frame()
        if frame is None:
            return None
        fh, fw = frame.shape[:2]
        kx, ky = fw / 1920.0, fh / 1080.0
        x0, y0, w, h = 1350, 330, 470, 560
        roi = frame[int(y0 * ky):int((y0 + h) * ky), int(x0 * kx):int((x0 + w) * kx)]
        if roi.size == 0:
            return None
        return roi[::4, ::4].astype(np.int16)

    def _screen_pixels(self):
        """整屏粗粒度快照：用于确认按键前后的页面确实相同，而不只看某一块菜单区域。"""
        frame = self._frame()
        if frame is None:
            return None
        return frame[::8, ::8].astype(np.int16)

    def _open_detail(self) -> bool:
        """A 打开菜单 → ↓（用像素变化确认真的移了）→ A 进入详情。

        铁律：↓ 没有生效时绝不按 A —— 那一下会“选择”当前项，可能把宝可梦带走。
        """
        # 如果等待期间按 A 已经把菜单打开了，先 B 取消，避免再按 A 选中「选择」
        if self._settle_menu_open():
            self.log("see", "发现有残留的宝可梦菜单 → 先按 B 取消")
            self.press("B", note="取消菜单", wait_ms=500)
        # 残留的「不带宝可梦…确定吗」也要先取消：这东西上面按 A 就等于同意离开
        for _ in range(2):
            if not self._leave_ask_here():
                break
            self.log("see", "残留「不带宝可梦」确认框 → 按 B 取消（绝不按 A）")
            self.press("B", note="取消确认框", wait_ms=600)
        # 结算列表的入场动画还没结束时，第一次 A 可能被游戏吞掉。先等画面稳定再按。
        if not self._stable(500, 3.5):
            self.log("warn", "结算列表画面还在变化，暂不按 A 开菜单（避免动画期间按键被吞或点错）")
            self._dump_frame("menu_unstable")
            return False
        list_pixels = self._menu_pixels()
        list_screen = self._screen_pixels()
        menu_seen = False
        for attempt in range(2):
            if attempt:
                self._sleep(300)
                if not self._stable(500, 2.5):
                    self.log("warn", "重按前结算列表仍在变化 → 不重按 A")
                    break
            self.press("A", note="打开宝可梦菜单" if attempt == 0 else "重新打开宝可梦菜单（首次未生效）", wait_ms=600)
            # A 有时会直接落到「查看能力」（菜单记住了上次位置），那同样是详情页
            if self._ocr_here("summary_panel", ("名字", "初训家", "ID")):
                self.log("see", "A 直接打开了详情页（菜单记住了上次位置）")
                return True
            # 菜单有淡入动画 + 采集有延迟。第一次短等，确认列表确实没变化才允许重按一次。
            if self._wait_text("settle_menu", ("查看能力", "选择", "取消"), 5.0 if attempt == 0 else 10.0):
                menu_seen = True
                break
            if attempt:
                break
            now_pixels = self._menu_pixels()
            now_screen = self._screen_pixels()
            menu_roi_same = (
                list_pixels is not None and now_pixels is not None
                and now_pixels.shape == list_pixels.shape
                and float(np.abs(now_pixels - list_pixels).mean()) <= 2.0
            )
            if list_screen is not None and now_screen is not None and now_screen.shape == list_screen.shape:
                screen_delta = np.abs(now_screen - list_screen)
                screen_mean = float(screen_delta.mean())
                # 允许录像噪声/小闪烁，但整屏大块区域一变（弹出菜单、详情、确认框）就绝不能补按。
                changed_ratio = float((screen_delta.max(axis=2) > 18).mean()) if screen_delta.ndim == 3 else 0.0
                screen_same = screen_mean <= 1.5 and changed_ratio <= 0.01
            else:
                screen_same = False
            visually_same = bool(menu_roi_same and screen_same)
            # 重新识别整页：仍能看到结算标题、没有菜单/详情/离开确认，整屏及菜单区域都与按 A 前一致。
            # 任一不满足（例如菜单其实开了但 OCR 漏读，或别处弹出新窗口）都不重按，避免第二下 A 误选。
            still_list = (
                self._settle_list_here() and not self._settle_menu_open()
                and not self._leave_ask_here() and not self._ocr_here("summary_panel", ("名字", "初训家", "ID"))
            )
            if not (visually_same and still_list):
                self.log("warn", "按 A 后没有识别到菜单，但画面不能确认仍是原结算列表 → 为安全不重按 A")
                self._dump_frame("menu_fail")
                return False
            self.log("warn", "第一次按 A 后画面仍是原结算列表（可能入场动画期间按键被吞）→ 等稳定后只重按同一个 A 一次")
        if not menu_seen:
            self.log("warn", "按 A 没打开宝可梦菜单（存一张画面到 logs 便于排查）")
            self._dump_frame("menu_fail")
            return False
        before = self._menu_pixels()
        if before is None:
            self.log("warn", "拿不到画面，按 B 取消菜单")
            self.press("B", note="取消菜单", wait_ms=500)
            return False
        moved = False
        for _ in range(2):
            self.press("DOWN", note="移到「查看能力」", wait_ms=350)
            after = self._menu_pixels()
            if after is not None and after.shape == before.shape:
                if float(np.abs(after - before).mean()) > 2.0:
                    moved = True
                    break
            before = after
        if not moved:
            self.log("warn", "按 ↓ 菜单没有变化 → 按 B 取消，绝不冒险按 A")
            self.press("B", note="取消菜单", wait_ms=500)
            return False
        self.press("A", note="进入查看能力", wait_ms=800)
        if not self._wait_text("summary_panel", ("名字", "初训家", "ID"), 3.0):
            self.log("warn", "A 后没进详情页（可能落在了「取消」）→ 按 B 回列表")
            self._dump_frame("detail_fail")
            self.press("B", note="回列表", wait_ms=500)
            return False
        return True

    def _detail_shift(self, key: str) -> bool:
        prev = self._detail_name()
        self.press(key, note="切换查看的宝可梦", wait_ms=700)
        end = self._now() + 2.0
        while self._now() < end:
            self._check()
            now = self._detail_name()
            if now and now != prev:
                return True
            self._sleep(150)
        return False

    def _detail_goto(self, cur: int, target: int) -> bool:
        """详情之间移动。列表详情的 ↑/↓ 是**循环**的：
        ↓ 是 1→2→…→n→1，↑ 是 1→n→n-1→…→1。
        所以从 cur 到 target 不能只看「大小」，要按循环算最短路径，
        否则从 #1 去 #4（n=4）会按 3 次 ↓ 而不是 1 次 ↑。
        """
        if target == cur:
            return True
        n = len(self._trip_catches) or max(cur, target)
        if n <= 1:
            return False
        up = (cur - target) % n or n       # ↑：序号减 1，1 绕回 n
        down = (target - cur) % n or n     # ↓：序号加 1，n 绕回 1
        key, steps = ("UP", up) if up <= down else ("DOWN", down)
        for _ in range(steps):
            if not self._detail_shift(key):
                return False
        return True

    def _back_to_list(self) -> bool:
        """回到「选1只」列表。

        已经在列表上就**不要再按 B**：B 会弹出「不带宝可梦…确定吗」确认框，
        而标题「选1只」仍留在画面上，只看标题会误判成"已经回到列表"，
        后面的按键就全落到确认框上了。
        """
        on_list = self._settle_list_here() and \
            not self._ocr_here("summary_panel", ("名字", "初训家", "ID"))
        if on_list:
            for _ in range(2):
                if not self._leave_ask_here():
                    break
                self.log("see", "列表上残留确认框 → B 取消")
                self.press("B", note="取消确认框", wait_ms=600)
            return True
        self.press("B", note="返回选择列表", wait_ms=700)
        if not self._wait_text("settle_title", ("选1只", "捉到宝可梦"), 2.5):
            return False
        for _ in range(2):
            if not self._leave_ask_here():
                break
            self.log("see", "返回时弹出确认框 → B 取消")
            self.press("B", note="取消确认框", wait_ms=600)
        return True

    def _take_from_list(self, want_idx: int = 0, boss_idx: int = 0) -> bool:
        """在「选1只」列表上：A 开菜单 → 确认高亮在「选择」→ A 带走。

        神兽硬闸：目标等于神兽、或比神兽还靠后，直接拒绝，一个键都不按。
        """
        if boss_idx and want_idx == boss_idx:
            self.log("error", f"目标 #{want_idx} 就是神兽 → 铁律：绝不带走")
            return False
        if boss_idx and want_idx > boss_idx:
            self.log("error", f"目标 #{want_idx} 超出神兽 #{boss_idx} → 索引异常，绝不带走")
            return False
        # 第二道兜底：就算 boss 标记丢了（投球失败/索引错位），列表最后一只也是神兽位，
        # 一律不碰。宁可这趟不带，也不能把神兽带走。
        if want_idx and len(self._trip_catches) and want_idx >= len(self._trip_catches):
            self.log("error", f"目标 #{want_idx} 落在列表最后一只（神兽位）→ 绝不带走")
            return False
        # ① 打开菜单：必须真的看到「选择 / 查看能力」才算开
        if not self.press_when("A", self._settle_list_here,
                               ("settle_menu", ("选择", "查看能力")),
                               note="打开宝可梦菜单", wait_ms=700,
                               timeout=2.5, dump_tag="take_menu"):
            return False
        # ② 不移动光标：菜单打开时高亮固定在「选择」，A 就是带走。
        #    以前这里要读「高亮在第几项」，但菜单整体会跟着光标行上下浮动，
        #    写死坐标迟早失效；改成「A 后验证是不是详情页」，不用位置判断。
        self._timing_finish("take")
        self.press("A", note="选择带走", wait_ms=900)
        if self._ocr_here("summary_panel", ("名字", "初训家", "ID")):
            self.log("warn", "A 打开的是详情页（高亮不在「选择」）→ B 返回，不带走")
            self.press("B", note="返回列表", wait_ms=500)
            return False
        # ④ 选完「选择」之后，游戏还要按 A 过「确定 / 下一步 / 继续」几屏。
        #    这里固定再按 A（每次 1.1 秒），直到列表消失；不再依赖“有没有对话文字”。
        for _ in range(4):
            if self._await_gone(self._settle_list_here, 1.6):
                return True
            self.press("A", note="确认带走", wait_ms=1100)
        left = not self._settle_list_here()
        if not left:
            self.log("warn", "带走没确认成功：列表还在")
            self._dump_frame("take_fail")
        return left

    def _take_current(self, want_idx: int = 0, boss_idx: int = 0) -> bool:
        """从详情页返回列表（光标停在最后看的那只）→ 再按带走流程。"""
        if not self._back_to_list():
            self.log("warn", "B 没能回到选择列表")
            return False
        return self._take_from_list(want_idx, boss_idx)

    def _settle_with_shiny(self, take: str) -> str:
        """结算前逐只查闪光。

        返回：stop=已停在闪光页（要停引擎）；taken=已带走；fallback=回列表按常规流程。
        """
        n = len(self._trip_catches)
        if n <= 0:
            return "fallback"
        boss_captured = bool((self._trip_catches[-1] or {}).get("boss"))
        self.log("info", f"【⑧ 闪光检查】本趟捕获 {n} 只 → 打开查看能力逐只检查"
                         + ("（神兽已捕获）" if boss_captured else ""))
        if not self._open_detail():
            self.log("warn", "没能打开「查看能力」页")
            self._notify("incomplete", "", 0.0, boss_captured, "没能打开查看能力页")
            self._back_to_list()
            # 神兽在列表里却确认不了 → 绝不自动带走
            return "unsafe" if (take == "shiny" and boss_captured) else "fallback"
        records = []
        shot_done: set[int] = set()
        # 神兽序号：最后一个捕获且标记 boss。必须在遍历前算好，
        # 这样“扫到神兽那一刻”就能立刻停手，而不是扫完再回头判断。
        boss_idx = n if (self._trip_catches[-1] or {}).get("boss") else 0
        # 2026-12-05：改成**按 ↑ 遍历**。列表详情里 ↓ 走到最后一只（神兽），
        # ↑ 走到第一只；详情的上下是循环的，所以从第一只按 ↑ 会绕到最后一只（神兽），
        # 再按 ↑ 依次是倒数第二…第二只。这样能尽早看到神兽、早确认早停手。
        # 顺序：1 → n → n-1 → … → 2。注意：n=2 时最后停在神兽 #2，
        # 不能假设遍历结束光标一定在普通宝可梦上；不带走前统一由
        # _ensure_ordinary_leave_target() 检查并移离神兽。
        order = [1] + list(range(n, 1, -1))
        cur = 1
        for seq, i in enumerate(order):
            if seq > 0:
                if not self._detail_shift("UP"):
                    self.log("warn", f"第 {i} 只详情没切过去，停止检查")
                    break
                cur = i
            name = self._detail_name()
            # 调试复盘：只对神兽这一次判定截图（普通宝可梦不存）；在按任何键/判闪之前保存当前整页。
            if boss_idx and i == boss_idx:
                self._save_boss_judge_shot(i, name)
            key, score = self._hit(("闪光",))
            shiny = bool(key)
            # 神兽闪优先判断：**在按任何键之前**（截图键也不能按）
            boss_hit = bool(boss_idx and i == boss_idx and (shiny or float(score) >= 70.0))
            if shiny and not boss_hit and i not in shot_done:
                shot_done.add(i)
                # 第一次查到时按一次 Switch 的截图键（相册里留证），同一只不再重复
                try:
                    self.press("CAPTURE", note="截图（相册）", wait_ms=400)
                except Exception:  # noqa: BLE001
                    pass
                shot = ""
                try:
                    shot = self._save_shiny_shot(i, name)
                except Exception:  # noqa: BLE001
                    pass
                self._notify("normal", name, float(score), False,
                             f"第 {i} 只 · 本趟捕获 {len(self._trip_catches)} 只", shot)
            records.append({"i": i, "name": name, "shiny": shiny, "score": float(score)})
            self.log("see", f"结算检查 {i}/{n}：{name or '未读出'} → "
                            f"{'★闪光' if shiny else '普通'}（{score:.0f} 分）")
            # ========================================================
            # 【铁律】神兽闪：**在这一瞬间就停手**
            #   · 只把当前帧写成电脑里的 JPG（不按 CAPTURE、不按任何键）
            #   · 不再翻其他宝可梦（用户明确：神兽闪了，其他闪一概不要）
            #   · 标记安全停下 → 结束本轮；开关打开时由回调退出程序
            # 灰区（≥70 分但没到模板阈值）也按闪光处理，安全优先。
            # ========================================================
            if boss_hit:
                if not shiny:
                    self.log("warn", f"神兽闪光分数 {score:.0f} 在灰色区间 → 按闪光处理（安全优先）")
                shot = ""
                try:
                    shot = self._save_shiny_shot(i, name, boss=True)     # 只写文件，不发按键
                except Exception:  # noqa: BLE001
                    pass
                self.mark_shiny(boss=True)
                self._safety_stop = True
                self._boss_shiny_hit = True
                self._notify("boss", name, float(score), True,
                             f"本趟捕获 {len(self._trip_catches)} 只 · 截图作为附件发送", shot)
                self.state = "最终段·闪光·已停（神兽）"
                self.say("神兽闪光 → 立即停手，程序即将完全退出")
                self.log("warn", "【铁律】神兽闪光 → 立即停止：不按任何键，不再检查其他宝可梦")
                if self._boss_exit:
                    self.log("warn", "【铁律】神兽闪光 → 程序将完全退出，之后不会再启动")
                    if self.on_boss_shiny:
                        try:
                            self.on_boss_shiny()
                        except Exception:  # noqa: BLE001
                            pass
                else:
                    self.log("warn", "【铁律】神兽闪光 → 已停止（开关关闭：不退出程序）")
                return "stop"
        if len(records) != n:
            self._back_to_list()
            self.log("warn", "闪光检查没跑完整，无法确认神兽是否闪光")
            self._notify("incomplete", "", 0.0, boss_captured,
                         f"只检查了 {len(records)}/{n} 只")
            return "unsafe" if (take == "shiny" and boss_captured) else "fallback"
        # 遍历顺序是 1→n→n-1…→2，records 的 append 顺序≠序号顺序，
        # 后面按序号取（records[boss_idx-1]、records[k-1]）之前必须先排好。
        records.sort(key=lambda r: r["i"])

        boss_idx = n if (self._trip_catches[-1] or {}).get("boss") else 0
        # 神兽安全优先：分数落在 70~94 的灰色区间也按闪光处理（宁可停下，绝不带走）
        if boss_idx:
            bs = float(records[boss_idx - 1].get("score") or 0.0)
            if bs >= 70.0 and not records[boss_idx - 1]["shiny"]:
                self.log("warn", f"神兽闪光分数 {bs:.0f} 在灰色区间 → 按闪光处理（安全优先）")
                records[boss_idx - 1]["shiny"] = True
        if boss_idx and records[boss_idx - 1].get("name"):
            want = _dlg_norm(str((self.profile or {}).get("name") or ""))
            got = records[boss_idx - 1]["name"]
            if want and want not in got and got not in want:
                self.log("warn", f"神兽名字对不上：设置「{want}」/ 详情「{got}」→ 以程序设置为准")
        shinies = [r["i"] for r in records if r["shiny"]]
        self.log("info", f"闪光检查结果：{shinies or '无'}"
                         + (f"（神兽 #{boss_idx}）" if boss_idx else ""))

        for r in records:
            if r["shiny"] and r["i"] != boss_idx:
                self.mark_shiny()
        if boss_idx and boss_idx in shinies:
            self.mark_shiny(boss=True)

        # ============================================================
        # 【最高优先级铁律】神兽闪光 → 不做任何操作，直接退出程序
        #
        # 目的：防止后续任何“重试 / 自动恢复 / 自动重启”逻辑误操作，
        #       把已经闪了的神兽 带走、或把游戏关掉，导致这只闪光永久丢失。
        #
        # 规则（改这段前必须保证以下几条不被破坏）：
        #   1. 识别到神兽闪光后只允许「停止」，不允许再发送任何按键；
        #   2. 开关 boss_shiny_exit 打开时（默认）：整个程序立即退出，之后不自动启动；
        #   3. 开关关闭时：只停止并停在详情页 —— 绝不自动重启游戏、
        #      绝不自动重启程序、绝不带走任何宝可梦；
        #   4. 其它模块（auto_recover / 自动重启 / 恢复流程）必须检查
        #      _safety_stop 和 _boss_shiny_hit，不得覆盖这里的决定。
        # ============================================================
        if boss_idx and boss_idx in shinies:
            if cur != boss_idx and not self._detail_goto(cur, boss_idx):
                self.log("warn", "没能移回神兽详情页，就停在当前页")
            self.state = "最终段·闪光·已停（神兽）"
            self.say("神兽闪光 → 停在这里，程序即将完全退出")
            self._safety_stop = True
            self._boss_shiny_hit = True
            if self._boss_exit:
                self.log("warn", "【铁律】神兽闪光 → 程序将完全退出，之后不会再启动")
                if self.on_boss_shiny:
                    try:
                        self.on_boss_shiny()
                    except Exception:  # noqa: BLE001
                        pass
            else:
                self.log("warn", "【铁律】神兽闪光 → 已停止（开关关闭：不退出程序）")
                self.log("warn", "【铁律】绝不会自动重启游戏 / 自动重启程序 / 带走任何宝可梦")
            return "stop"

        others = [i for i in shinies if i != boss_idx]
        if others and take == "none":
            k = others[0]
            if cur != k and not self._detail_goto(cur, k):
                self.log("warn", "没能移到闪光详情页，就停在当前页")
            self.state = "最终段·闪光·已停"
            self.say("闪光，已停在详情页（不做反应）")
            return "stop"

        if others and take == "shiny":
            k = random.choice(others) if len(others) > 1 else others[0]
            self.log("info", f"带走闪光 #{k}（本趟共 {len(others)} 只闪）")
            if cur != k and not self._detail_goto(cur, k):
                self.log("warn", "没移到目标闪光页，退回普通结算")
                self._back_to_list()
                return "fallback"
            # 铁律：只带走「确认过是普通闪」的那一只，神兽一律不碰。
            # 名字读不出来**不能当成安全**——之前就是这里的空值让校验整段跳过，
            # 结果在索引错位时把神兽当普通闪带走了。现在读不出名字 = 放弃带走。
            landed = self._detail_name()
            if not landed:
                self.log("warn", "切过去后没读出名字 → 再确认一次（最多 1.5 秒）")
                end = self._now() + 1.5
                while self._now() < end and not landed:
                    self._sleep(200)
                    landed = self._detail_name()
            boss_name = records[boss_idx - 1]["name"] if boss_idx else ""
            want_name = records[k - 1].get("name") or ""
            if not landed:
                self.log("error", "名字始终读不出来 → 无法确认不是神兽，放弃带走，改为直接离开")
                self._back_to_list()
                return "leave"
            if boss_name and (landed == boss_name or boss_name in landed or landed in boss_name):
                self.log("warn", "切换后停在神兽页面 → 铁律：绝不带走，直接离开")
                self._back_to_list()
                return "leave"
            if want_name and want_name not in landed and landed not in want_name:
                self.log("warn", f"切到的页面「{landed}」不是目标「{want_name}」→ 不带走")
                self._back_to_list()
                return "leave"
            if not self._detail_shiny():
                self.log("warn", "二次确认没看到闪光标记，仍按设置尝试带走")
            if self._take_current(k, boss_idx):
                return "taken"
            # 找到闪却没能带走：绝不改成“不带走离开”，停下等人处理
            # 用户要求：普通闪不值得耽搁时间 → 当作“卡住”处理，退出游戏重进后继续刷
            self._take_fail = True
            self.last_error = "普通闪带走失败：按卡住处理（退出游戏 → 重新进入 → 继续刷）"
            self.log("warn", self.last_error)
            return "unsafe"

        # 没有任何普通闪光：绝不带走神兽（带走了普通形态就再也刷不了闪）→ 直接离开
        if take == "shiny":
            self.log("info", "本趟没有普通宝可梦闪光 → 按铁律不带走任何宝可梦（神兽也绝不带走），直接离开")
        # 只有走到这里才代表整趟闪光检查已经完成，并且神兽明确未闪。
        # 结算光标异常时，后续恢复只认这个证据，绝不在闪光未确认时重开游戏。
        self._shiny_check_clear = True
        self._back_to_list()
        return "leave"

    def _stage_settle(self, profile: dict[str, Any]) -> bool:
        """⑧ 结算。

        铁律：
          · 任何时候都不主动带走神兽（闪的、不闪的都不带）
          · 只带走「确认过是普通闪」的那一只；否则直接离开（B）继续下一轮
          · 不做反应：不带走，查到闪光就停在闪光页（神兽闪优先）
        """
        # 神兽球丢出去后还有捕获动画/结果过程；状态继续保持“最终段·捕获中”。
        # 这里先不改文案，真正识别到结算列表时再切入结算提示，避免提前错位。
        self.step = 4
        self._shiny_check_clear = False
        take = str((profile.get("settle") or {}).get("take") or "shiny")
        take = {"take": "shiny", "leave": "none"}.get(take, take)
        if take not in ("shiny", "none"):
            take = "shiny"
        flow = settings_mod.load().get("flow") or {}
        check_shiny = bool(flow.get("shiny_check", True))
        self.log("info", f"【⑧ 结算】策略={take} · 闪光检查={'开' if check_shiny else '关'}")
        self.log("warn", "【铁律】神兽闪=停下等你处理；神兽未闪=绝不带走神兽；只带确认过的普通闪")
        # 结算页上**一个键都不按**（A 会弹菜单，再按就可能把宝可梦带走）。
        # 认不出结算页就停下，绝不盲按。
        end_wait = self._now() + 40
        seen_title = False
        nudges = 0
        # 丢球后的捕获动画可能赶上采集断流。没有新鲜画面时保持运行并原地等待，
        # 逻辑时钟冻结，恢复后仍用原来的识别预算继续，不把“没有画面”当成神兽未闪。
        while self._now() < end_wait:
            self._check()
            if self._frame() is None:
                self._wait_for_capture_recovery("结算阶段没有新鲜画面")
                continue
            # 模板先判（~5ms）：结算列表帧实测 94 分，其它帧 ≤28 分。
            # 命中就不必再等 0.6~1 秒的 OCR —— 结算页能早好几秒被发现。
            if self._hit(("捉到",))[0] or \
                    self._ocr_here("settle_title", ("捉到宝可梦", "带回去的宝可梦", "选1只")):
                seen_title = True
                break
            # 列表其实已经到了、只是标题没认出来：出现菜单/确认框就立刻收手
            if self._leave_ask_here():
                self.log("see", "已出现「不带宝可梦」确认框 → 先 B 取消，按结算页处理")
                self.press("B", note="取消确认框", wait_ms=600)
                seen_title = True
                break
            if self._settle_menu_open():
                self.log("see", "已出现宝可梦菜单 → 停止推进，按结算页处理")
                seen_title = True
                break
            # 只在「底部确实有一句新对话」时才按 A 推进；没对话就纯等，绝不盲按。
            # 旧对话残留（>1.5 秒）不算，避免在列表页上把 A 打成「打开菜单」。
            fresh = bool(self._dialog_text()) and (self._now() - self._dlg_last_t) < 1.5
            if fresh and nudges < 8:
                nudges += 1
                self._press_step("A", "推进结算动画", timeout=1.0)
                # 按完必须回头看：A 有没有把菜单打出来（这会连带下一手 A 变成「带走」）
                if self._await(self._settle_menu_open, 0.9):
                    # 菜单已经打开 = 结算列表其实早就到了（A 落在列表上）。
                    # 这里按 B 取消后，_open_detail 还会再检查一次残留，
                    # 造成「A→菜单→B→又检测→B」的多余往返。
                    # 直接交棒：_open_detail 开头会统一清掉残留菜单/确认框。
                    self.log("see", "推进时打开了宝可梦菜单 → 停在结算页交棒（清理交给下一步）")
                    seen_title = True
                    break
            else:
                self._sleep(250)
        if seen_title:
            self.state = "最终段·结算·等提示"
            self.phase = "结算"
            self.log("info", "结算列表已识别：固定等满 1 秒，并确认画面稳定后再按 A 打开详情（避免入场动画吞键）")
            # 识别到列表 ≠ 游戏已经接受输入：固定等满 1 秒再进入开菜单流程（随后还会等画面稳定）。
            self._sleep(1000)
        if not seen_title:
            # 结算页没认出来 = 列表里可能有神兽闪光，绝不能自动关游戏恢复
            self._safety_stop = True
            self._notify("incomplete", "", 0.0, True, "没认出结算页（一个键都没按）")
            self.last_error = "没认出结算页，为避免误带走神兽，一个键都没按，已停下"
            self.log("error", self.last_error)
            raise StopRequested
        self.state = "最终段·结算"

        if check_shiny and self._trip_catches and not self._dry_run:
            outcome = self._settle_with_shiny(take)
            if outcome == "stop":
                self.state = "最终段·闪光·已停"
                self._safety_stop = True
                self.last_error = "闪光：已停在详情页等你处理（不会自动继续，也不会重启游戏）"
                self.log("warn", "已停在闪光宝可梦页面，等你处理")
                raise StopRequested
            if outcome == "taken":
                self.log("info", "普通闪光已带走（神兽没动）")
                if not self._stage_restart(90):
                    self.last_error = "收尾没推进到洞口，已停下（避免下一轮在错误画面盲按）"
                    self.log("error", self.last_error)
                    raise StopRequested
                return True
            if outcome == "unsafe":
                # 没确认完闪光 = 可能漏看神兽闪 → 绝不自动关游戏/重启
                if not getattr(self, "_take_fail", False):
                    self._safety_stop = True
                    self.last_error = ("没能完整确认闪光情况，为安全起见本趟不带走任何宝可梦，已停下。"
                                       "请手动确认后再继续")
                self.log("error", self.last_error)
                raise StopRequested
            # outcome == "leave"：不带走，直接离开
        elif take == "shiny":
            # 检查没开 / 没有捕获记录：既然不能确认，就绝不带走任何宝可梦
            self.log("warn", "闪光检查没开启或本趟没有捕获记录 → 本趟不带走任何宝可梦")

        if take == "none":
            self.state = "最终段·结算·等你操作"
            self.log("warn", "【⑧ 结算】不做反应：不带走，停在这一页，等你操作")
            self.say("结算页：不做反应，等你操作…")
            self._stage_restart(0)
            return True

        # 不带走：光标移到非神兽 → B → A（只按一次，验证不过就停下）
        boss_only = bool(self._trip_catches and len(self._trip_catches) == 1
                         and (self._trip_catches[-1] or {}).get("boss"))
        if boss_only:
            self.log("warn", "【⑧ 单只神兽】列表里只有神兽 → 不移动光标，只走 B 确认流程")
        self.say("结算：不带走，退出中…")
        if not self._leave_settle(boss_only=boss_only):
            self.last_error = self.last_error or "结算页没退出，已停下（避免误按带走）"
            n = len(self._trip_catches)
            boss_idx = n if n and (self._trip_catches[-1] or {}).get("boss") else 0
            if getattr(self, "_settle_cursor_retry", False) and self._cursor_restart_allowed(n, boss_idx):
                # 光标移动/确认失败且整趟已确认神兽不闪：交给 _run 退出游戏重进后继续刷。
                self.log("warn", "【恢复】结算光标无法安全落到普通宝可梦，且神兽已确认未闪 → 退出游戏重新进入后继续刷")
                raise StopRequested
            # 其余情况（闪光、未完整确认、安全锁）仍然只能停下，绝不自动重启游戏。
            self._safety_stop = True
            self.log("error", self.last_error)
            raise StopRequested
        self._timing_commit(profile)
        if not self._stage_restart(90):
            self.last_error = "收尾没推进到洞口，已停下（避免下一轮在错误画面盲按）"
            self.log("error", self.last_error)
            raise StopRequested
        return True
