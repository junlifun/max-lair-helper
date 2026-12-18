# -*- coding: utf-8 -*-
"""关底闪安全锁与结算光标落位的纯逻辑测试（不启动引擎线程、不碰手柄）。"""
from __future__ import annotations

import importlib.util
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# 测试环境没有 OpenCV 时只需占位：这些用例不调用任何图像算法。
if importlib.util.find_spec("cv2") is None and "cv2" not in sys.modules:
    sys.modules["cv2"] = types.ModuleType("cv2")

from core import engine as engine_mod
from core.engine import Engine, StopRequested


class _PadMustNotPress:
    def __init__(self):
        self.calls: list[str] = []

    def press(self, buttons, **kwargs):
        self.calls.append(buttons)
        raise AssertionError(f"安全停止后不该发送按键：{buttons}")


class _FakeTime:
    def __init__(self):
        self.now = 0.0

    def time(self):
        self.now += 0.25
        return self.now


class SafetyLockTests(unittest.TestCase):
    def test_saved_flow_switches_apply_without_saving_ui(self):
        e = Engine.__new__(Engine)
        e._auto_recover = False
        e._boss_exit = True
        e.apply_flow_settings({"auto_recover": False, "boss_shiny_exit": False})
        self.assertFalse(e._auto_recover)
        self.assertFalse(e._boss_exit)
        e.apply_flow_settings({})
        self.assertTrue(e._auto_recover)
        self.assertTrue(e._boss_exit)
        e.apply_flow_settings({"auto_recover": True, "boss_shiny_exit": False})
        self.assertTrue(e._auto_recover)
        self.assertFalse(e._boss_exit)

    def test_press_is_blocked_by_either_safety_flag(self):
        for flag in ("_safety_stop", "_boss_shiny_hit"):
            with self.subTest(flag=flag):
                e = Engine.__new__(Engine)
                e._safety_stop = False
                e._boss_shiny_hit = False
                setattr(e, flag, True)
                e._last_activity = 0
                e._check = lambda: (_ for _ in ()).throw(AssertionError("不应进入按键前检查"))
                e._dry_run = False
                e._pad = _PadMustNotPress()
                with self.assertRaises(StopRequested):
                    e.press("A", "绝不能发出的按键")
                self.assertEqual(e._pad.calls, [])

    def test_recovery_refuses_both_flags_even_force(self):
        for flag in ("_safety_stop", "_boss_shiny_hit"):
            with self.subTest(flag=flag):
                e = Engine.__new__(Engine)
                e._safety_stop = False
                e._boss_shiny_hit = False
                setattr(e, flag, True)
                e.last_error = ""
                e._auto_recover = True
                logs: list[tuple] = []
                e.log = lambda *a, **k: logs.append(a)
                e._pad = _PadMustNotPress()
                self.assertFalse(e._recover_game(force=True))
                self.assertEqual(e._pad.calls, [])
                self.assertIn("拒绝", e.last_error)
                self.assertTrue(logs)
                self.assertTrue(getattr(e, flag))

    def test_restart_and_leave_refuse_when_locked(self):
        e = Engine.__new__(Engine)
        e._safety_stop = True
        e._boss_shiny_hit = True
        logs: list[tuple] = []
        e.log = lambda *a, **k: logs.append(a)
        e._pad = _PadMustNotPress()
        self.assertFalse(e._stage_restart(90))
        self.assertFalse(e._leave_settle())
        self.assertEqual(e._pad.calls, [])
        self.assertGreaterEqual(len(logs), 2)

    def test_recover_allowed_treats_shenshou_as_forbidden(self):
        self.assertFalse(Engine._recover_allowed("已触发神兽安全停手，拒绝恢复"))
        self.assertFalse(Engine._recover_allowed("神兽闪光"))
        self.assertTrue(Engine._recover_allowed("没认出当前页面"))


def _leave_engine(catches: list[dict], selections, *, time_factory=None):
    e = Engine.__new__(Engine)
    e._trip_catches = catches
    e._safety_stop = False
    e._boss_shiny_hit = False
    e.last_error = ""
    e._settle_list_here = lambda: True
    e._ocr_here = lambda *a, **k: False
    seq = iter(selections)
    e._settle_list_sel = lambda: next(seq)
    e._check = lambda: None
    e._sleep = lambda ms: None
    e.pressed = []

    def press(buttons, **kwargs):
        e.pressed.append(buttons)
        if buttons in ("A", "B"):
            raise AssertionError(f"落位未确认前绝不能按 {buttons}")

    e.press = press
    e.logs: list[tuple] = []
    e.log = lambda *a, **k: e.logs.append(a)
    e.dumped: list[str] = []
    e._dump_frame = lambda tag: e.dumped.append(tag)
    return e


class LeaveTargetTests(unittest.TestCase):
    BOSS_ONLY = [{"boss": True}]
    ONE_EACH = [{"boss": False}, {"boss": True}]

    def test_only_god_is_unavoidable_exception(self):
        e = _leave_engine(self.BOSS_ONLY, [])
        self.assertTrue(e._ensure_ordinary_leave_target())
        self.assertEqual(e.pressed, [])

    def test_no_god_marked_needs_no_move(self):
        e = _leave_engine([{"boss": False}, {"boss": False}], [])
        self.assertTrue(e._ensure_ordinary_leave_target())
        self.assertEqual(e.pressed, [])

    def test_already_on_ordinary_does_not_press(self):
        e = _leave_engine(self.ONE_EACH, [1, 1])
        self.assertTrue(e._ensure_ordinary_leave_target())
        self.assertEqual(e.pressed, [])
        self.assertIn("普通宝可梦 #1", str(e.logs[-1]))

    def test_two_catches_cursor_on_god_moves_up_and_verifies_ordinary(self):
        e = _leave_engine(self.ONE_EACH, [2, 2, 1, 1])
        self.assertTrue(e._ensure_ordinary_leave_target())
        self.assertEqual(e.pressed, ["UP"])
        self.assertFalse(e._safety_stop)

    def test_three_catches_cursor_on_god_moves_to_ordinary(self):
        e = _leave_engine([{"boss": False}, {"boss": False}, {"boss": True}],
                          [3, 3, 2, 2])
        self.assertTrue(e._ensure_ordinary_leave_target())
        self.assertEqual(e.pressed, ["UP"])

    def test_unknown_highlight_stops_without_any_key(self):
        e = _leave_engine(self.ONE_EACH, [None] * 20)
        with mock.patch.object(engine_mod, "time", _FakeTime()):
            self.assertFalse(e._ensure_ordinary_leave_target())
        self.assertTrue(e._safety_stop)
        self.assertEqual(e.pressed, [])
        self.assertIn("无法确认", e.last_error)

    def test_move_not_confirmed_stops_without_b_a_and_saves_frame(self):
        e = _leave_engine(self.ONE_EACH, [2, 2] + [2] * 20)
        with mock.patch.object(engine_mod, "time", _FakeTime()):
            self.assertFalse(e._ensure_ordinary_leave_target())
        self.assertEqual(e.pressed, ["UP"])
        self.assertTrue(e._safety_stop)
        self.assertIn("未能确认", e.last_error)
        self.assertIn("leave_target_fail", e.dumped)

    def test_not_on_list_stops_without_any_key(self):
        e = _leave_engine(self.ONE_EACH, [])
        e._settle_list_here = lambda: False
        self.assertFalse(e._ensure_ordinary_leave_target())
        self.assertTrue(e._safety_stop)
        self.assertEqual(e.pressed, [])
        self.assertIn("不在结算列表", e.last_error)


if __name__ == "__main__":
    unittest.main(verbosity=2)
