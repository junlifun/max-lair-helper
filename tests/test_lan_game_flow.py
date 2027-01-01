# -*- coding: utf-8 -*-
"""21 系列 LAN 自动化全链路：逐步识图导航、组合键两帧、成功确认、恢复接入与调试取消。"""
from __future__ import annotations

import sys
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import app as app_mod  # noqa: E402
from core.engine import Engine, StopRequested  # noqa: E402
from core.pad import NEUTRAL_REPORT, PadClient, build_report  # noqa: E402


def _menu(pos: tuple[int, int]) -> dict:
    cells = [210.0] * 10
    cells[pos[0] * 5 + pos[1]] = 31.0
    return {
        "menu": True, "selected": pos, "cells": cells, "red_ratio": 0.631,
        "settings_selected": pos == (1, 4),
    }


def _bare_engine() -> Engine:
    e = Engine.__new__(Engine)
    e.logs = []
    e.last_error = ""
    e._last_see = {}
    e.pressed = []
    e.combos = []
    e.log = lambda level, message, **data: e.logs.append((level, message))
    e.say = lambda text: e.logs.append(("say", text))
    e._dump_frame = lambda tag: None
    e.press = lambda key, **kw: e.pressed.append(key)
    return e


class PadComboTests(unittest.TestCase):
    def test_hold_combo_holds_L_R_then_adds_left_stick_and_always_releases(self):
        pad = PadClient()
        reports: list[str] = []
        pad.send = reports.append
        with patch("core.pad.time.sleep") as slept:
            pad.hold_combo(["L", "R"], ["LSTICK"], lead_ms=180, hold_ms=450)
        self.assertEqual(reports, [
            build_report(["L", "R"]),
            build_report(["L", "R", "LSTICK"]),
            NEUTRAL_REPORT.hex(),
        ])
        self.assertEqual(int.from_bytes(bytes.fromhex(reports[0])[:2], "little"), 0x0030)
        self.assertEqual(int.from_bytes(bytes.fromhex(reports[1])[:2], "little"), 0x0430)
        self.assertEqual(int.from_bytes(bytes.fromhex(reports[2])[:2], "little"), 0)
        self.assertEqual([c.args[0] for c in slept.call_args_list], [0.18, 0.45])

    def test_hold_combo_release_runs_even_when_second_send_fails(self):
        pad = PadClient()
        reports: list[str] = []

        def send(report: str):
            if report == build_report(["L", "R", "LSTICK"]):
                raise ConnectionError("disconnected")
            reports.append(report)

        pad.send = send
        with patch("core.pad.time.sleep"):
            with self.assertRaises(ConnectionError):
                pad.hold_combo(["L", "R"], ["LSTICK"], 10, 30)
        self.assertEqual(reports[-1], NEUTRAL_REPORT.hex(),
                         "组合键发送失败也必须发中性报告松开")


class MenuNavigationTests(unittest.TestCase):
    def test_reference_top_left_to_settings_uses_one_left_then_one_down(self):
        e = _bare_engine()
        states = iter([_menu((0, 4)), _menu((1, 4))])
        e._wait_menu_state = lambda timeout=0: next(states)
        self.assertTrue(e._move_lan_cursor_to_settings(_menu((0, 0))))
        self.assertEqual(e.pressed, ["LEFT", "DOWN"],
                         "左上按左绕到右上，再按下到右下设置；每一步都重新识图")

    def test_cursor_not_at_top_left_uses_actual_visual_position_not_fixed_count(self):
        e = _bare_engine()
        states = iter([_menu((1, 2)), _menu((1, 3)), _menu((1, 4))])
        e._wait_menu_state = lambda timeout=0: next(states)
        self.assertTrue(e._move_lan_cursor_to_settings(_menu((1, 1))))
        self.assertEqual(e.pressed, ["RIGHT", "RIGHT", "RIGHT"])
        self.assertTrue(any("亮度" in msg and "设置" in msg for _lvl, msg in e.logs))

    def test_left_no_wrap_falls_back_to_right_and_still_verifies_each_step(self):
        e = _bare_engine()
        states = iter([
            _menu((0, 0)),  # 按左后没换行
            _menu((0, 1)), _menu((0, 2)), _menu((0, 3)), _menu((0, 4)),
            _menu((1, 4)),
        ])
        e._wait_menu_state = lambda timeout=0: next(states)
        self.assertTrue(e._move_lan_cursor_to_settings(_menu((0, 0))))
        self.assertEqual(e.pressed, ["LEFT", "RIGHT", "RIGHT", "RIGHT", "RIGHT", "DOWN"])

    def test_cursor_does_not_blindly_keep_pressing_when_it_never_moves(self):
        e = _bare_engine()
        e._wait_menu_state = lambda timeout=0: _menu((0, 1))
        self.assertFalse(e._move_lan_cursor_to_settings(_menu((0, 1))))
        self.assertEqual(e.pressed, ["RIGHT", "RIGHT", "RIGHT"],
                         "同一个方向最多重试两次，仍不动就安全停下")
        self.assertIn("光标仍在", e.last_error)

    def test_flow_order_x_move_a_combo_success_a_b(self):
        e = _bare_engine()
        e._safety_stop = False
        e._boss_shiny_hit = False
        e._dry_run = False
        e._wait_lan_initial = lambda timeout=0: True
        e._wait_menu_state = lambda timeout=0: _menu((0, 0))
        events: list[str] = []
        e.press = lambda key, **kw: events.append("press:" + key)
        e._move_lan_cursor_to_settings = lambda state=None: events.append("move-visual") or True
        e._wait_lan_option = lambda timeout=0: events.append("option-visual") or True
        e._toggle_lan_and_wait_success = lambda: events.append("combo-wait-success") or True
        e._leave_lan_success_to_initial = lambda: events.append("success-A-B") or True
        self.assertTrue(e._enable_lan_mode_from_initial())
        self.assertEqual(events, [
            "press:X", "move-visual", "press:A", "option-visual",
            "combo-wait-success", "success-A-B",
        ])

    def test_option_page_requires_visual_title_and_never_presses_a_blind_second_time(self):
        e = _bare_engine()
        e._safety_stop = False
        e._boss_shiny_hit = False
        e._dry_run = False
        e._wait_lan_initial = lambda timeout=0: True
        e._wait_menu_state = lambda timeout=0: _menu((1, 4))
        e._move_lan_cursor_to_settings = lambda state=None: True
        e._wait_lan_option = lambda timeout=0: False
        self.assertFalse(e._enable_lan_mode_from_initial())
        self.assertEqual(e.pressed, ["X", "A"])
        self.assertIn("OPTION", e.last_error)


class LanToggleTests(unittest.TestCase):
    def setUp(self):
        self.e = _bare_engine()
        self.e._safety_stop = False
        self.e._boss_shiny_hit = False
        self.e._dry_run = False
        self.e._single_step = False
        self.e.state = ""
        self.e.capture = None
        self.e._check = lambda: None
        self.e._wait_menu_state = lambda timeout=0: {}
        self.e._lan_option_visible = lambda: True
        self.e._return_to_option_after_off = lambda: True
        self.e.press_combo = lambda holds, press, **kw: self.e.combos.append((list(holds), list(press)))

    def test_success_waits_for_white_panel_and_does_not_resend_combo(self):
        self.e._wait_after_lan_toggle = lambda timeout: ("success", {})
        self.assertTrue(self.e._toggle_lan_and_wait_success())
        self.assertEqual(self.e.combos, [(["L", "R"], ["LSTICK"])])
        self.assertEqual(self.e.pressed, [], "成功之前/之后都不补按其他菜单键")

    def test_progress_prompt_waits_without_repeating_combo(self):
        clock = [100.0]
        self.e._now = lambda: clock[0]
        self.e._sleep = lambda ms: clock.__setitem__(0, clock[0] + 1.0)
        self.e._wait_after_lan_toggle = lambda timeout: ("progress", {})
        seq = iter([
            {"ok": False, "white": 0.05, "off": False},
            {"ok": True, "white": 0.94, "off": False},
        ])
        self.e._lan_success_state = lambda: next(seq)
        self.assertTrue(self.e._toggle_lan_and_wait_success())
        self.assertEqual(len(self.e.combos), 1, "看到正在开启后绝不能重复按组合键")

    def test_if_first_combo_turns_existing_lan_off_it_retries_once_to_finish_on(self):
        results = iter([
            ("off", {"white": 0.94, "raw": "已结束局域网模式。"}),
            ("success", {"white": 0.94}),
        ])
        self.e._wait_after_lan_toggle = lambda timeout: next(results)
        self.assertTrue(self.e._toggle_lan_and_wait_success())
        self.assertEqual(len(self.e.combos), 2)

    def test_no_feedback_retries_once_only_while_still_on_option(self):
        self.e._wait_after_lan_toggle = lambda timeout: ("none", {})
        self.e._sleep = lambda ms: None
        self.assertFalse(self.e._toggle_lan_and_wait_success())
        self.assertEqual(len(self.e.combos), 2)
        self.assertIn("既没看到开启进度，也没看到白色成功提示", self.e.last_error)

    def test_engine_press_combo_uses_two_step_hold_and_refuses_safety_lock(self):
        e = _bare_engine()
        e._safety_stop = False
        e._boss_shiny_hit = False
        e._single_step = False
        e._dry_run = False
        e.capture = None
        e._check = lambda: None
        e._log_action = lambda note: None
        e.step_index = 0
        calls = []
        e.pad = SimpleNamespace(hold_combo=lambda holds, press, **kw: calls.append((holds, press, kw)))
        e.press_combo(["L", "R"], ["LSTICK"], lead_ms=180, hold_ms=450, note="开启")
        self.assertEqual(calls[0][0], ["L", "R"])
        self.assertEqual(calls[0][1], ["LSTICK"])
        self.assertEqual(calls[0][2]["lead_ms"], 180)
        self.assertEqual(calls[0][2]["hold_ms"], 450)
        e._safety_stop = True
        with self.assertRaises(StopRequested):
            e.press_combo(["L", "R"], ["LSTICK"])


class RecoveryAndDebugTests(unittest.TestCase):
    def _recover_engine(self, initial: bool, save: bool = False):
        e = Engine.__new__(Engine)
        e._safety_stop = False
        e._boss_shiny_hit = False
        e._auto_recover = True
        e._game_restarted = False
        e.last_error = ""
        e.state = ""
        e._current_stage_name = lambda: "阶段1"
        e._stage_name = lambda n: "阶段1"
        e._check = lambda: None
        e._sleep = lambda ms: None
        e._now = lambda: 100.0
        e.logs = []
        e.log = lambda level, message, **data: e.logs.append((level, message))
        e.press = lambda *a, **k: None
        e._dump_frame = lambda tag: None

        def ocr(key, *a, **k):
            if key in ("home_hint", "home_close_tip"):
                return True
            return bool(save and key == "save_ask")

        e._ocr_here = ocr
        e._lan_initial_visible = lambda: initial
        e.enable_calls = []
        e._enable_lan_mode_from_initial = lambda: e.enable_calls.append(1) or True
        return e

    def test_recovery_waits_for_21_1_then_enables_lan_before_continuing(self):
        e = self._recover_engine(initial=True)
        self.assertTrue(e._recover_game(force=True, enable_lan=True))
        self.assertEqual(e.enable_calls, [1])
        self.assertTrue(e._game_restarted)
        self.assertTrue(any("21-1" in msg and "识别" in msg for _lvl, msg in e.logs))
        # 初始基准出现后不再补按 A 推进对话。
        self.assertTrue(any("已识别到21-1" in msg for _lvl, msg in e.logs))

    def test_lan_recovery_refuses_prompt_pages_when_21_1_was_not_seen(self):
        e = self._recover_engine(initial=False, save=True)
        self.assertFalse(e._recover_game(force=True, enable_lan=True))
        self.assertEqual(e.enable_calls, [])
        self.assertIn("没有识别到21-1无对话框基准", e.last_error)

    def test_debug_does_restart_enable_lan_then_enter_match_without_opening_room(self):
        e = _bare_engine()
        e._safety_stop = False
        e._boss_shiny_hit = False
        e._game_restarted = False
        e.state = ""
        e.phase = ""
        e._check = lambda: None
        events = []
        e._force_restart_game_to_initial = (
            lambda: events.append("force_restart") or True)
        e._enable_lan_mode_from_initial = (
            lambda: events.append("enable_lan") or True)
        e._stage_enter_lair = lambda: events.append(("enter_lair",)) or True
        e._stage_open_room = lambda: (_ for _ in ()).throw(
            AssertionError("调试不得点击大家一起挑战/继续开房"))
        self.assertTrue(e.debug_restart_enable_lan_and_enter_match())
        self.assertEqual(events, ["force_restart", "enable_lan", ("enter_lair",)])
        self.assertTrue(any("没有点击" in msg for _lvl, msg in e.logs))

    def test_debug_force_restart_runs_fixed_keys_without_any_home_or_page_ocr_gate(self):
        e = _bare_engine()
        e._safety_stop = False
        e._boss_shiny_hit = False
        e._game_restarted = False
        e.state = ""
        e.phase = ""
        e._check = lambda: None
        e._now = lambda: 100.0
        e._sleep = lambda ms: None
        e._ocr_here = lambda *a, **k: (_ for _ in ()).throw(
            AssertionError("强制重开段不应依赖 HOME/页面的 OCR 结果来放行"))
        e._lan_initial_visible = lambda: True
        e._stage_name = lambda n: "阶段1"
        self.assertTrue(e._force_restart_game_to_initial())
        self.assertEqual(e.pressed, ["HOME", "X", "A", "A"],
                         "必须先完成 HOME退出→X→A关闭→等待→A重开，再等21-1并按X")
        self.assertTrue(e._game_restarted)
        self.assertTrue(any("不依赖当前页面识别" in msg for _lvl, msg in e.logs))
        self.assertTrue(any("已按 A 关闭游戏并等待 8 秒" in msg for _lvl, msg in e.logs))
        self.assertTrue(any("下一步按 X" in msg for _lvl, msg in e.logs))

    def test_debug_cancel_clears_alive_so_next_check_stops_immediately(self):
        api = object.__new__(app_mod.Api)
        api.engine = SimpleNamespace(
            _alive=threading.Event(), _gate=threading.Event(),
            state="正在重开", last_error="")
        api.engine._alive.set()
        api._debug_lan_lock = threading.Lock()
        api._debug_lan_running = True
        api._debug_lan_phase = "running"
        api._debug_lan_message = ""
        api._debug_lan_started_at = time.time()
        api._debug_lan_cancel = threading.Event()
        api.logs = []
        api.log = lambda level, message, **kw: api.logs.append((level, message))
        out = app_mod.Api.debug_lan_cancel(api)
        self.assertTrue(out["ok"])
        self.assertFalse(api.engine._alive.is_set(), "第二次点击必须清掉 alive，下一次等待/按键前立即停")
        self.assertTrue(api.engine._gate.is_set())
        self.assertTrue(api._debug_lan_cancel.is_set())
        self.assertIn("立即停止整个自动化步骤", "\n".join(m for _l, m in api.logs))

    def test_engine_start_is_blocked_while_debug_lan_runs(self):
        api = object.__new__(app_mod.Api)
        api.engine = SimpleNamespace(running=False)
        api._debug_lan_running = True
        out = app_mod.Api.engine_start(api, "p1")
        self.assertFalse(out["ok"])
        self.assertIn("调试流程", out["error"])

    class _FakeDebugEngine:
        def __init__(self, body):
            self.running = False
            self._alive = threading.Event()
            self._gate = threading.Event()
            self._paused = threading.Event()
            self._dry_run = True
            self._single_step = True
            self._finish_requested = False
            self._user_stop_requested = False
            self._safety_stop = False
            self._boss_shiny_hit = False
            self.state = "空闲"
            self.last_error = ""
            self.called = threading.Event()
            self.alive_seen = False
            self.body = body

        def debug_restart_enable_lan_and_enter_match(self):
            self.alive_seen = self._alive.is_set()
            self.called.set()
            return bool(self.body(self))

    def _debug_api(self, engine):
        api = object.__new__(app_mod.Api)
        api.engine = engine
        api._debug_lan_lock = threading.Lock()
        api._debug_lan_running = False
        api._debug_lan_phase = ""
        api._debug_lan_message = ""
        api._debug_lan_started_at = 0.0
        api._debug_lan_cancel = threading.Event()
        api.logs = []
        api.log = lambda level, message, **kw: api.logs.append((level, message))
        return api

    def _wait_not_running(self, api, timeout=3.0):
        end = time.time() + timeout
        while time.time() < end:
            if not api._debug_lan_running:
                return True
            time.sleep(0.01)
        return False

    def test_debug_job_runs_under_forced_alive_and_restores_flags_after_success(self):
        engine = self._FakeDebugEngine(lambda e: True)
        api = self._debug_api(engine)
        out = app_mod.Api.debug_lan_start(api)
        self.assertTrue(out["ok"])
        self.assertTrue(engine.called.wait(1.0))
        self.assertTrue(self._wait_not_running(api))
        self.assertTrue(engine.alive_seen, "调试方法运行时 engine._alive 必须被置位")
        self.assertFalse(engine._alive.is_set(), "调试结束必须恢复原来的非运行状态")
        self.assertTrue(engine._dry_run and engine._single_step, "原演练/单步设置要还原")
        self.assertEqual(api._debug_lan_phase, "done")
        self.assertEqual(engine.state, "空闲")
        self.assertFalse(api._debug_lan_running)

    def test_second_debug_click_cancels_and_job_exits_as_cancelled(self):
        def body(e):
            while e._alive.is_set():
                time.sleep(0.01)
            raise StopRequested

        engine = self._FakeDebugEngine(body)
        api = self._debug_api(engine)
        self.assertTrue(app_mod.Api.debug_lan_start(api)["ok"])
        self.assertTrue(engine.called.wait(1.0))
        out = app_mod.Api.debug_lan_cancel(api)
        self.assertTrue(out["ok"])
        self.assertTrue(self._wait_not_running(api))
        self.assertEqual(api._debug_lan_phase, "cancelled")
        self.assertFalse(api._debug_lan_running)
        self.assertTrue(any("立即停止" in msg for _lvl, msg in api.logs))


class LanDebugUiContractTests(unittest.TestCase):
    def test_debug_button_has_start_confirm_toggle_stop_and_never_selects_challenge(self):
        html = (ROOT / "ui" / "index.html").read_text(encoding="utf-8")
        js = (ROOT / "ui" / "app.js").read_text(encoding="utf-8")
        self.assertIn('id="btnDebugLan"', html)
        self.assertIn("调试：重开并开启局域网", html)
        for token in (
            'apiOk("debug_lan_start")', 'apiOk("debug_lan_cancel")',
            "const dbgLanBtn", "S.debugLanStarting", "S.debugLanCancelling",
            "S.debugLanLocalRunning", "const live = !!job.running || !!S.debugLanLocalRunning;",
            "const viewRunning = !!job.running || !!S.debugLanLocalRunning;",
            "停止调试（重开+局域网）", "再次点击这个按钮会立即停止整个流程",
            "不会点击「大家一起挑战」",
            "不依赖当前页面识别，直接执行：", "按 Home 返回桌面（补按一次防漏接）",
        ):
            self.assertIn(token, js)
        self.assertIn('"debug_lan_start", "debug_lan_cancel"', js)


if __name__ == "__main__":
    unittest.main()
