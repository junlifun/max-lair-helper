# -*- coding: utf-8 -*-
"""悬浮窗运行数据：启动即计时的粗进度、单调显示进度、计时开始不重置 UI 时钟。"""
from __future__ import annotations

import sys
import threading
import time
import unittest
from unittest.mock import patch
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

try:  # 开发环境自带 Python 没有 cv2；装有运行时的环境会真正执行以下引擎行为测试。
    import core.engine as engine_mod
    from core.engine import Engine
except ModuleNotFoundError:  # pragma: no cover - 仅在精简测试解释器下走这里
    Engine = None  # type: ignore[assignment]


def _bare_engine() -> Engine:
    e = Engine.__new__(Engine)
    e._paused = threading.Event()
    e._pause_started = 0.0
    e._paused_total = 0.0
    e.step = 0
    e.phase = ""
    e.step_started = 0.0
    e._step_started_active = 0.0
    e._timing_started = False
    e._timing_finished = False
    e._timing_resume = False
    e._timing_plan = None
    e._timing_ops = []
    e._timing_times = []
    e._timing_started_at = 0.0
    e._timing_last_at = 0.0
    e._timing_plan_idx = 0
    e._timing_turn = 0
    e._timing_mismatch = False
    e._progress_floor = 0.0
    e.log = lambda *a, **k: None
    return e


@unittest.skipIf(Engine is None, "当前测试解释器没有安装 cv2，请在带安装版运行时的环境执行引擎行为测试")
class FloatProgressRuntimeTests(unittest.TestCase):
    def test_constructed_engine_idle_status_has_history_fields(self):
        """真实构造器即使从未 start，state 接口也不能因缺少 _timing_stats 报500。"""
        e = Engine(None, None, None)
        st = e.status()
        self.assertFalse(st["running"])
        self.assertEqual(st["timing_basis"], "")
        self.assertEqual(st["timing_samples"], 0)
        self.assertEqual(st["timing_total"], 0.0)

    def test_progress_grows_immediately_after_start_before_depart(self):
        e = _bare_engine()
        e._step_started_active = time.perf_counter() - 12.0
        early = e._progress_pct()
        e._step_started_active = time.perf_counter() - 24.0
        later = e._progress_pct()
        self.assertGreater(early, 0.0)
        self.assertGreater(later, early)
        self.assertLess(later, 10.0)
        self.assertAlmostEqual(early, 7.2 * 12.0 / 47.0, delta=0.15)

    def test_display_progress_never_drops_when_switching_to_learned_timeline(self):
        e = _bare_engine()
        seq = iter([0.3, 1.2, 2.4, 2.0, 1.1, 2.8, 50.0, 100.0])
        e._progress_pct = lambda: next(seq)
        shown = [e._display_progress_pct() for _ in range(8)]
        self.assertEqual(shown, [0.3, 1.2, 2.4, 2.4, 2.4, 2.8, 50.0, 100.0])
        self.assertEqual(shown, sorted(shown))

    def test_timing_begin_does_not_reset_clock_started_at_engine_start(self):
        e = _bare_engine()
        e.profile = {}
        e._ui_clock_started_at = 100.0
        e._stage_ui_started_at = 100.0
        e._session_ui_started_at = 100.0
        e._active_now = lambda: 112.5
        e._timing_begin()
        self.assertEqual(e._ui_clock_started_at, 100.0)
        self.assertEqual(e._stage_ui_started_at, 100.0)
        self.assertEqual(e._session_ui_started_at, 100.0)
        self.assertEqual(e._timing_started_at, 112.5)
        self.assertTrue(e._timing_started)

    def test_timing_begin_initializes_clock_if_entered_from_legacy_resume(self):
        e = _bare_engine()
        e.profile = {}
        e._ui_clock_started_at = 0.0
        e._stage_ui_started_at = 0.0
        e._session_ui_started_at = 0.0
        e._active_now = lambda: 50.0
        e._timing_begin()
        self.assertEqual(e._ui_clock_started_at, 50.0)
        self.assertEqual(e._stage_ui_started_at, 50.0)
        self.assertEqual(e._session_ui_started_at, 50.0)
        self.assertEqual(e._timing_started_at, 50.0)

    def test_new_run_clears_stale_settle_phase_and_96_percent_floor(self):
        e = _bare_engine()
        e.state = "空闲"
        e.phase = "收尾"
        e.step = 4
        e.detail = "上一轮残留"
        e.progress = 96.0
        e._progress_floor = 96.0
        e._progress_at = 123.0
        ui_started = time.perf_counter()
        # 第二次开始时先清上一轮提示与进度，再计算新局；不会沿用旧收尾的 96%。
        e._reset_ui_progress_at(ui_started)
        self.assertEqual(e.state, "阶段1·准备中")
        self.assertEqual(e.phase, "准备")
        self.assertEqual(e.step, 0)
        self.assertEqual(e.detail, "")
        self.assertEqual(e.progress, 0.0)
        self.assertEqual(e._progress_floor, 0.0)
        self.assertEqual(e._step_started_active, ui_started)
        self.assertLess(e._progress_pct(), 0.2)
        self.assertLess(e._display_progress_pct(), 0.2)

    def test_route_followup_shows_actions_only_when_npc_is_configured(self):
        e = _bare_engine()
        none = {"npc_researcher": "none", "npc_bag": {"mode": "none"}}
        self.assertEqual(e._planned_npc_state(none), "")
        self.assertEqual(e._route_followup_state(none, "决定要走这条路"), "阶段1·等待选择技能")
        self.assertEqual(e._route_followup_state(None, ""), "阶段1·等待选择技能")
        self.assertEqual(e._route_followup_state(None, "", True), "最终段·等待选择技能")
        self.assertEqual(e._route_followup_state(None, "", next_index=3), "阶段3·等待选择技能")
        self.assertEqual(e._battle_wait_state(False, 2), "阶段2·等待选择技能")
        self.assertEqual(e._route_followup_state(none, "有树果掉在地上"), "阶段1·路上事件-树果自动回复")

        researcher = {"npc_researcher": "swap", "npc_bag": {"mode": "none"}}
        self.assertEqual(e._planned_npc_state(researcher), "路上事件-研究员换宝可梦")
        self.assertEqual(e._route_followup_state(researcher, "决定要走这条路"), "阶段1·路上事件-研究员换宝可梦")
        bag = {"npc_researcher": "none", "npc_bag": {"mode": "pick"}}
        self.assertEqual(e._planned_npc_state(bag), "路上事件-背包客按清单选道具")
        both = {"npc_researcher": "swap", "npc_bag": {"mode": "pick"}}
        self.assertEqual(e._planned_npc_state(both), "路上事件-研究员换人/背包客选道具")
        self.assertEqual(e._planned_npc_state(both, only="研究员"), "路上事件-研究员换宝可梦")
        self.assertEqual(e._planned_npc_state(both, only="背包客"), "路上事件-背包客按清单选道具")
        # 实际随机事件 ≠ 方案预设：只预设研究员时随机遇到背包客，不误报为研究员操作。
        self.assertEqual(e._planned_npc_state(researcher, only="背包客"), "")

    def test_route_confirm_updates_state_after_three_seconds_without_extra_press(self):
        e = _bare_engine()
        clock = [1000.0]
        samples = []
        pressed = []
        e._check = lambda: None
        e._ocr_here = lambda roi, words: "route" if roi == "route_prompt" else ""
        e._dialog_text = lambda: ""
        e.say = lambda *a, **k: None

        def fake_press(key, note="", wait_ms=0, **kw):
            pressed.append((key, note))
            clock[0] += wait_ms / 1000.0
            return True

        def fake_sleep(ms):
            clock[0] += ms / 1000.0
            samples.append((clock[0], e.state))

        e.press = fake_press
        e._sleep = fake_sleep
        prev = {"index": 1, "npc_researcher": "none", "npc_bag": {"mode": "none"}}
        with patch.object(engine_mod.time, "time", side_effect=lambda: clock[0]):
            ok = e._stage_route({"index": 1, "route": 1}, prev)
        self.assertTrue(ok)
        # 原有投票只按一次 A，没有新增确认或按键。
        self.assertEqual([x[0] for x in pressed], ["A"])
        # 3 秒前保持选路；到点立即变为等待战斗选技能，之后保持到该方法自然返回。
        confirmed = e._route_followup_at - 3.0
        changed = [(t, s) for t, s in samples if s != "阶段1·选路"]
        self.assertTrue(changed)
        first_at, first_state = changed[0]
        self.assertEqual(first_state, "阶段1·等待选择技能")
        self.assertGreaterEqual(first_at - confirmed, 3.0)
        self.assertLess(first_at - confirmed, 3.3)
        self.assertEqual(e.state, "阶段1·等待选择技能")

    def test_settle_cursor_reads_fixed_top_rows_for_one_to_four_catches(self):
        """真机 1 只裁图高亮行在 y≈412；不能按 (4-n)*52 下移，否则 2 只时把神兽读成普通 #1。"""
        import numpy as np
        e = _bare_engine()
        for n in (1, 2, 3, 4):
            for selected in range(1, n + 1):
                frame = np.full((1080, 1920, 3), (190, 70, 150), dtype=np.uint8)
                cy = 412 + (selected - 1) * 105
                frame[cy - 45:cy + 46, 1050:1820] = (12, 12, 12)
                e._trip_catches = [{"boss": i == n - 1} for i in range(n)]
                e._frame = lambda _f=frame: _f
                self.assertEqual(e._settle_list_sel(), selected, f"{n} 只，实际高亮第 {selected} 行")
        # 粉色空背景不能被当成黑色高亮行。
        e._trip_catches = [{"boss": False}, {"boss": True}]
        e._frame = lambda: np.full((1080, 1920, 3), (190, 70, 150), dtype=np.uint8)
        self.assertIsNone(e._settle_list_sel())

    def test_finish_requested_waits_current_trip_then_stops_before_next(self):
        e = _bare_engine()
        e.profile = {}
        e._dry_run = True
        e._alive = threading.Event()
        e._alive.set()
        e._dlg_stop = threading.Event()
        e._finish_requested = False
        e._auto_recover = False
        e._safety_stop = False
        e._take_fail = False
        e._guard_stop = False
        e._door_missed = False
        e._early_settle = False
        e._single_step = False
        e.last_error = ""
        e.last_result = ""
        e.on_stat = None
        e.wins = e.fails = e.trips = e.session_trips = e.session_wins = e.session_fails = 0
        e.session_recoveries = e.recoveries = 0
        e.trip_ended = 0.0
        e._thread = type("AliveThread", (), {"is_alive": lambda self: True})()
        calls = []

        def one_adventure(profile):
            calls.append(1)
            if len(calls) == 1:
                # 模拟用户在实跑中通过按钮/悬浮窗发出「结束停止」。
                self.assertTrue(e.request_finish())
                self.assertTrue(e._finish_requested)
            return True

        e._one_adventure = one_adventure
        e._sleep = lambda ms: None
        e._run()
        self.assertEqual(len(calls), 1, "请求后必须先把当前这一趟完整跑完，但绝不能开下一趟")
        self.assertFalse(e._finish_requested)
        self.assertTrue(e._dlg_stop.is_set())
        self.assertEqual(e.state, "空闲")

    def test_confirmed_boss_not_shiny_cursor_failure_forces_game_restart_then_continues(self):
        """自动恢复总开关关闭也要重进：这是唯一被明确要求强制恢复的结算分支。"""
        e = _bare_engine()
        e.profile = {}
        e._dry_run = True
        e._alive = threading.Event()
        e._alive.set()
        e._dlg_stop = threading.Event()
        e._finish_requested = False
        e._auto_recover = False
        e._safety_stop = False
        e._boss_shiny_hit = False
        e._take_fail = False
        e._guard_stop = False
        e._settle_cursor_retry = False
        e._shiny_check_clear = False
        e._door_missed = False
        e._early_settle = False
        e._single_step = False
        e.last_error = ""
        e.last_result = ""
        e.on_stat = None
        e._thread = type("AliveThread", (), {"is_alive": lambda self: True})()
        e.wins = e.fails = e.trips = e.session_trips = e.session_wins = e.session_fails = 0
        e.session_recoveries = e.recoveries = 0
        e.trip_ended = 0.0
        calls = []
        recoveries = []

        def one_adventure(profile):
            calls.append(1)
            if len(calls) == 1:
                e._shiny_check_clear = True
                e._settle_cursor_retry = True
                e.last_error = "把结算光标移离神兽后未能确认落在普通宝可梦上"
                raise engine_mod.StopRequested
            e._finish_requested = True
            return True

        def recover(force=False):
            recoveries.append(force)
            return True

        e._one_adventure = one_adventure
        e._recover_game = recover
        e._sleep = lambda ms: None
        e._run()
        self.assertEqual(recoveries, [True], "确认神兽未闪的光标失败必须退出重进而不能干停")
        self.assertEqual(len(calls), 2, "重进游戏后应继续重新刷，直到用户又请求结束停止")
        self.assertEqual(e.recoveries, 1)
        self.assertEqual(e.session_recoveries, 1)
        self.assertFalse(e._settle_cursor_retry)
        self.assertFalse(e._shiny_check_clear)
        self.assertFalse(e._safety_stop)
        self.assertEqual(e.last_error, "")

    def test_match_screen_needs_white_panel_and_two_fresh_confirmations(self):
        e = _bare_engine()
        e._match_panel_white = lambda: False
        e._hit = lambda keys: ("一起挑战", 100.0)       # 模拟过渡帧的孤立模板高分
        e._ocr_here = lambda *a, **k: ""
        self.assertEqual(e._match_screen_state(waiting=False), "",
                         "没有真实右下白色按钮时，单个模板再高分也不能认成匹配菜单")
        seq = iter(["menu", "menu"])
        e._match_screen_state = lambda waiting=True: next(seq, "")
        e._sleep = lambda ms: None
        e._check = lambda: None
        self.assertEqual(e._confirm_match_screen(waiting=False), "menu")
        seq2 = iter(["menu", ""])
        e._match_screen_state = lambda waiting=True: next(seq2, "")
        self.assertEqual(e._confirm_match_screen(waiting=False), "",
                         "只出现一帧的闪报必须丢弃")

    def _open_room_engine(self, screen, start=1000.0):
        """用虚拟时钟驱动开房循环；screen(clock, presses) 模拟游戏画面。"""
        e = _bare_engine()
        e.state = "阶段1·匹配界面"
        e._ensure_host = lambda: None
        e.host_status = None
        e._check = lambda: None
        e.press_log = []
        e._match_menu_sel = lambda: 1
        e._sleep_log = []
        clock = [start]

        def fake_sleep(ms):
            clock[0] += float(ms) / 1000.0
            e._sleep_log.append(int(ms))

        def fake_press(key, note="", wait_ms=0, **kw):
            e.press_log.append((key, note, round(clock[0] - start, 2)))
            clock[0] += float(wait_ms or 0) / 1000.0

        e._sleep = fake_sleep
        e.press = fake_press
        e._match_screen_state = lambda *a, **k: screen(clock[0], e.press_log)
        # 只有已经在房间内准备就绪后才等得到租借页；刚点完大家一起挑战时仍为未知/等待。
        e._wait_ocr = lambda *a, **k: screen(clock[0], e.press_log) == "room"
        return e, clock

    def test_match_menu_waits_for_last_a_to_settle_and_never_reclicks_entering_wait(self):
        """进洞最后一下 A 已经选中时，菜单残影期间绝不能再按 A；只等匹配/房间。"""
        def screen(now, pressed):
            if now < 1000.8:
                return "menu"          # 刚进菜单（实际是上一下 A 的结果，可能已经选中）
            if now < 1012.0:
                return "waiting"       # 等待队友，绝不能按键
            return "room"

        e, clock = self._open_room_engine(screen)
        with patch.object(engine_mod.time, "time", side_effect=lambda: clock[0]):
            self.assertTrue(e._stage_open_room())
        self.assertEqual([x[0] for x in e.press_log], ["A"], "只允许在房间内按一次准备就绪")
        self.assertEqual(e.press_log[0][1], "准备就绪")

    def test_stable_match_menu_presses_join_once_then_waits_without_a(self):
        joined_at = [None]

        def screen(now, pressed):
            if not pressed:
                return "menu"
            if joined_at[0] is None:
                joined_at[0] = now
            if now - joined_at[0] < 8.0:
                return "waiting"
            return "room"

        e, clock = self._open_room_engine(screen)
        with patch.object(engine_mod.time, "time", side_effect=lambda: clock[0]):
            self.assertTrue(e._stage_open_room())
        join_presses = [(k, n, t) for k, n, t in e.press_log if n == "大家一起挑战"]
        self.assertEqual(len(join_presses), 1, "菜单稳定后只按一次大家一起挑战")
        self.assertGreaterEqual(join_presses[0][2], 1.6, "必须静置确认，不能看到菜单就抢按")
        self.assertEqual([n for _, n, _ in e.press_log], ["大家一起挑战", "准备就绪"])
        self.assertTrue(any(ms == 400 for ms in e._sleep_log), "等待状态应保持静默轮询")

    def test_after_join_unknown_screen_never_falls_through_to_a_or_b_fallbacks(self):
        """按过大家一起挑战后，转场误识别也不能落入洞口/存档兜底而补按 A/B。"""
        def screen(now, pressed):
            if not pressed:
                return "menu"
            if now < 1010.0:
                return ""              # 转场/采集延迟，识别不出状态
            return "room"

        e, clock = self._open_room_engine(screen)

        def forbidden(*a, **k):
            raise AssertionError("已选择大家一起挑战，等待期间禁止进入任何会按键的兜底识别")

        e._ocr_here = forbidden
        with patch.object(engine_mod.time, "time", side_effect=lambda: clock[0]):
            self.assertTrue(e._stage_open_room())
        self.assertEqual([(k, n) for k, n, _ in e.press_log],
                         [("A", "大家一起挑战"), ("A", "准备就绪")])

    def test_move_cursor_waits_through_opening_animation_before_trusting_position(self):
        """09:25 实跑无按键时读数从1漂到别行：短暂连续相同不是稳定，须跨过动画。"""
        e = _bare_engine()
        clock = [1000.0]
        seq = iter([0, 0, 1, 1, 1, 1, 3, 3, 3, 3, 3, 3])
        e._move_cursor_slot = lambda: next(seq, 0)
        e._sleep = lambda ms: clock.__setitem__(0, clock[0] + ms / 1000.0)
        with patch.object(engine_mod.time, "time", side_effect=lambda: clock[0]):
            got = e._stable_move_cursor(quiet_ms=420, query_timeout=5.0)
        self.assertEqual(got, 3, "动画中停留在1的几帧不能当作最终位置")
        self.assertGreater(clock[0] - 1000.0, 1.1)

    def test_move_step_uses_default_timing_and_closed_loop_corrects_overshoot(self):
        """模拟一次 DOWN 连移三格到4：只能继续看真实位置修正到2，不能盲按固定次数。"""
        e = _bare_engine()
        clock = [1000.0]
        state = {"pos": 1, "keys": [], "holds": []}
        e._sleep = lambda ms: clock.__setitem__(0, clock[0] + ms / 1000.0)
        e._move_cursor_slot = lambda: state["pos"]

        def fake_press(key, note="", wait_ms=0, **kw):
            state["keys"].append(key)
            state["holds"].append(kw.get("hold_ms"))
            if key == "DOWN":
                state["pos"] = 4 if state["pos"] == 1 else min(4, state["pos"] + 1)  # 首次按住连发过冲
            elif key == "UP":
                state["pos"] = max(1, state["pos"] - 1)

        e.press = fake_press
        with patch.object(engine_mod.time, "time", side_effect=lambda: clock[0]):
            got = e._step_move(target=2, cur=1)
        self.assertEqual(got, 2)
        self.assertEqual(state["pos"], 2)
        self.assertEqual(state["keys"], ["DOWN", "UP", "UP"])
        self.assertTrue(all(ms is None for ms in state["holds"]),
                        "识别修好后恢复已验证的默认按键时长，不再沿用未证实的超短按")
        self.assertTrue(all(x in ("UP", "DOWN") for x in state["keys"]))

    def test_dynamax_move_step_retries_stable_read_without_extra_direction(self):
        """极巨招式换行动画可超过旧2.4秒窗口；光标已到位时只能原地重读，不能补按或盲A。"""
        e = _bare_engine()
        clock = [1000.0]
        state = {"pos": 1, "keys": [], "down_at": None}
        e._sleep = lambda ms: clock.__setitem__(0, clock[0] + ms / 1000.0)

        def fake_press(key, note="", wait_ms=0, **kw):
            state["keys"].append(key)
            if key == "DOWN":
                state["down_at"] = clock[0]
                state["pos"] = 2

        def cursor():
            if state["down_at"] is None:
                return 1
            return 2 if clock[0] >= state["down_at"] + 5.0 else 0

        e.press = fake_press
        e._move_cursor_slot = cursor
        with patch.object(engine_mod.time, "time", side_effect=lambda: clock[0]):
            got = e._step_move(target=2, cur=1)
        self.assertEqual(got, 2)
        self.assertEqual(state["keys"], ["DOWN"], "等待动画时绝不能追加方向键")
        self.assertNotIn("A", state["keys"])
        self.assertGreaterEqual(clock[0] - 1000.0, 5.0)

    def test_move_arrow_detector_rejects_white_unselected_row_with_dark_text(self):
        """复刻10:38病根：真实箭头在第2行，未选中的白底黑字第4行不能拿最高分。"""
        import cv2
        import numpy as np
        e = _bare_engine()
        frame = np.full((1080, 1920, 3), (100, 140, 180), dtype=np.uint8)
        # 只在尚未展开为技能条内容的左侧小区域画一个约53×70的 > 形深色游标。
        y = int(e._MOVE_CURSOR_NORMAL_Y[1] * 1080)
        pts = np.array([[1262, y - 36], [1315, y], [1262, y + 36],
                        [1262, y + 19], [1285, y], [1262, y - 19]], dtype=np.int32)
        cv2.fillPoly(frame, [pts], (8, 8, 8))
        # 未选中的第4行是白底，里面是深灰文字：旧 dark<75 会被文字骗过，
        # 新判据只认左侧凸出的 > 形，不读技能条内的白底/文字。
        y4 = int(e._MOVE_CURSOR_NORMAL_Y[3] * 1080)
        frame[y4 - 42:y4 + 42, 1260:1800] = 255
        frame[y4 - 45:y4 + 45, 1298:1540:4] = 60   # 模拟深灰技能文字笔画
        e._frame = lambda: frame
        self.assertEqual(e._move_cursor_slot(), 2)

    def test_command_cursor_moves_only_one_step_after_stable_confirmation(self):
        e = _bare_engine()
        clock = [1000.0]
        e._sleep = lambda ms: clock.__setitem__(0, clock[0] + ms / 1000.0)
        e._stable_cmd_sel = lambda *a, **k: 3 if e.state_marker == 3 else (2 if e.state_marker == 2 else 1)
        e.state_marker = 3
        keys = []

        def fake_press(key, **kw):
            keys.append(key)
            e.state_marker -= 1

        e.press = fake_press
        self.assertTrue(e._ensure_cmd_on_battle())
        self.assertEqual(keys, ["UP", "UP"], "逃走回到战斗需要逐格，不得凭一次误读只按一格")
        e.state_marker = 0
        e._stable_cmd_sel = lambda *a, **k: None
        keys.clear()
        self.assertFalse(e._ensure_cmd_on_battle())
        self.assertEqual(keys, [], "指令栏认不出时不能按任何方向键")

    def test_move_slot_refuses_a_when_target_cannot_be_confirmed(self):
        """反复过冲无法稳定到目标时返回False，绝不按 A 出招，也不盲发回顶连按。"""
        e = _bare_engine()
        clock = [1000.0]
        state = {"pos": 1, "keys": []}
        e._sleep = lambda ms: clock.__setitem__(0, clock[0] + ms / 1000.0)
        e._move_cursor_slot = lambda: state["pos"]

        def fake_press(key, note="", wait_ms=0, **kw):
            state["keys"].append(key)
            if key == "DOWN":
                state["pos"] = 4
            elif key == "UP":
                state["pos"] = 1

        e.press = fake_press
        with patch.object(engine_mod.time, "time", side_effect=lambda: clock[0]):
            self.assertFalse(e._move_to_slot(2))
        self.assertEqual(state["pos"], 1)
        self.assertNotIn("A", state["keys"])
        self.assertLessEqual(len(state["keys"]), 8, "必须有界，不能无限发方向键")
        self.assertTrue(all(k in ("UP", "DOWN") for k in state["keys"]))

    def test_final_capture_status_stays_capturing_until_settle_screen_is_seen(self):
        """凤王球动画中保持最终段·捕获中；识别到结算标题后才切结算文案。"""
        e = _bare_engine()
        clock = [1000.0]
        e.state = "最终段·捕获中"
        e.phase = "处理宝可梦"
        e._trip_catches = [{"boss": True}]
        e._dry_run = True
        e._shiny_check_clear = False
        e._safety_stop = False
        e.last_error = ""
        e._sleep = lambda ms: clock.__setitem__(0, clock[0] + ms / 1000.0)
        e._check = lambda: None
        e.log = lambda *a, **k: None
        e.say = lambda *a, **k: None
        e._frame = lambda: object()   # v0.4.14-v5 起结算等待会检查是否有新鲜帧；单元测试给假帧
        e._dialog_text = lambda: ""
        e._dlg_last_t = 0.0
        e._ocr_here = lambda *a, **k: ""
        e._leave_ask_here = lambda: False
        e._settle_menu_open = lambda: False
        seen_states = []
        hit_calls = []

        def fake_hit(keys):
            hit_calls.append(1)
            seen_states.append((e.state, e.phase))
            return ("捉到", 99.0) if len(hit_calls) >= 3 else ("", 0.0)

        e._hit = fake_hit
        entered_restart = []
        e._stage_restart = lambda timeout: entered_restart.append((e.state, e.phase)) or True
        with patch.object(engine_mod.time, "time", side_effect=lambda: clock[0]), \
                patch.object(engine_mod.settings_mod, "load", return_value={"flow": {"shiny_check": True}}):
            self.assertTrue(e._stage_settle({"settle": {"take": "none"}}))
        self.assertGreaterEqual(len(seen_states), 3)
        self.assertTrue(all(st == ("最终段·捕获中", "处理宝可梦") for st in seen_states),
                        "未识别到结算画面前不得提前显示结算状态")
        self.assertEqual(entered_restart, [("最终段·结算·等你操作", "结算")])

    def test_random_seed_normal_trip_still_commits_persistent_stage_history(self):
        """没填固定 seed 也必须学习：随机路线用跨路径阶段统计，不能返回后空手。"""
        e = _bare_engine()
        e._timing_started = True
        e._timing_finished = True
        e._timing_failed = False
        e._timing_outcome = "leave"
        e._timing_seed = ""
        e._timing_cfg = ""
        ops, times = _ops_times() if "_ops_times" in globals() else (None, None)
        if ops is None:
            from test_timing_history import _ops_times
            ops, times = _ops_times()
        e._timing_ops = ops
        e._timing_times = times
        prof = {"seed": "", "timings": []}
        e.profile = prof
        saved = []
        e.on_timing = lambda p, rows: saved.append((p, rows))
        e._timing_commit()
        self.assertTrue(saved)
        self.assertEqual(prof["timings"], saved[0][1])
        kinds = [r.get("kind") for r in prof["timings"]]
        self.assertIn("stage-totals-v2", kinds)
        self.assertNotIn(None, kinds, "空 seed 不应伪造精确路线条目")
        self.assertEqual(e._timing_stats["samples"], 1)
        self.assertGreater(e._timing_stats["total_s"], 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
