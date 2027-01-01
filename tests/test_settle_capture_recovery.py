"""采集无新帧时保持运行并等待恢复：不盲按、不自动停机、不刷日志。

口径（用户确认）：
- 普通阶段、结算阶段都只等待，不自动停止；只有用户主动停止才结束。
- 等待期间不识别、不按键；恢复后用原识别预算继续。
- 进入等待 / 恢复各一条日志，重试过程不刷屏。
"""
from __future__ import annotations

import sys
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core import engine as engine_mod  # noqa: E402
from core.engine import Engine, StopRequested  # noqa: E402


class _FakeTime:
    """给引擎模块用的可推进时钟；所有等待都走它，测试不会真的睡眠。"""

    def __init__(self, start: float = 1000.0, perf_start: float = 500.0) -> None:
        self.now = float(start)
        self.perf = float(perf_start)
        self.on_sleep = None
        self.sleeps = 0

    def time(self) -> float:
        return self.now

    def perf_counter(self) -> float:
        return self.perf

    def sleep(self, seconds: float) -> None:
        self.sleeps += 1
        self.now += max(0.0, float(seconds))
        self.perf += max(0.0, float(seconds))
        if self.on_sleep:
            self.on_sleep(self)


class _ReachedSettlement(Exception):
    pass


def _settle_engine(clock: _FakeTime, *, ready_at: float, recognizes: bool = False) -> Engine:
    e = Engine.__new__(Engine)
    e._safety_stop = False
    e._boss_shiny_hit = False
    e._shiny_check_clear = False
    e._trip_catches = []
    e.step = 0
    e.phase = ""
    e.state = ""
    e.last_error = ""
    e._dlg_last_t = -9999.0
    e.logs = []
    e.notifications = []
    e.on_log = lambda level, message, **data: e.logs.append((level, message))
    e._notify = lambda *args: e.notifications.append(args)
    e._alive = threading.Event()
    e._alive.set()
    e._paused = threading.Event()
    e._pause_started = 0.0
    e._paused_total = 0.0
    e._capture_waiting = False
    e._capture_wait_total = 0.0
    e._capture_wait_active_total = 0.0
    # 真实 _check 的 _track_step 等与本次判定无关；采集等待由下面显式进入。
    e._check = lambda: None
    e._frame = lambda: None if clock.now < ready_at else object()
    # 走引擎真身的“按键后等待”，同时用假时钟推进；不发送任何按键。
    e._sleep = lambda ms: clock.sleep(max(0.0, float(ms) / 1000.0))

    def hit(keys):
        if recognizes:
            raise _ReachedSettlement()
        return "", 0.0

    e._hit = hit
    e._ocr_here = lambda *a, **kw: False
    e._leave_ask_here = lambda: False
    e._settle_menu_open = lambda: False
    e._dialog_text = lambda: ""
    e._await = lambda *a, **kw: False
    e.press = lambda *a, **kw: None
    return e


def _wait_engine(clock: _FakeTime, *, ready_at: float, stop_at: float = float("inf")) -> Engine:
    e = Engine.__new__(Engine)
    e.state = "阶段1·战斗"
    e.phase = "战斗"
    e.detail = "正在战斗"
    e.last_error = ""
    e._safety_stop = False
    e._boss_shiny_hit = False
    e._alive = threading.Event()
    e._alive.set()
    e._paused = threading.Event()
    e._pause_started = 0.0
    e._paused_total = 0.0
    e._capture_waiting = False
    e._capture_wait_total = 0.0
    e._capture_wait_active_total = 0.0
    e._frame_cache = None
    e._frame_cache_at = 0.0
    e._frame_tok = 0
    e.capture = SimpleNamespace(stale=lambda: 55.0)
    e.logs = []
    e.notifications = []
    e.on_log = lambda level, message, **data: e.logs.append((level, message))
    e._notify = lambda *args: e.notifications.append(args)
    e._frame = lambda: None if clock.now < ready_at else object()
    clock.on_sleep = lambda c: (e._alive.clear() if c.now >= stop_at else None)
    return e


class CaptureWaitRecoveryTests(unittest.TestCase):
    def test_wait_freezes_engine_clocks_and_logs_once_each_side(self) -> None:
        clock = _FakeTime()
        e = _wait_engine(clock, ready_at=1003.0)
        with patch.object(engine_mod, "time", clock):
            active_before = e._active_now()
            Engine._wait_for_capture_recovery(e, "测试断帧")
            active_after = e._active_now()
            self.assertAlmostEqual(e._now(), 1000.0, places=6)
            self.assertAlmostEqual(active_after, active_before, places=6)
        self.assertAlmostEqual(clock.now, 1003.0)
        self.assertGreater(e._capture_wait_total, 0.0)
        self.assertFalse(e._capture_waiting)
        self.assertEqual(e.state, "阶段1·战斗")
        self.assertEqual(e.phase, "战斗")
        self.assertEqual(e.last_error, "")
        self.assertEqual(clock.sleeps, 12)
        self.assertEqual(sum(1 for lvl, msg in e.logs if lvl == "warn" and "测试断帧" in msg), 1)
        self.assertEqual(sum(1 for lvl, msg in e.logs if lvl == "info" and "采集画面已恢复" in msg), 1)
        self.assertFalse(any(lvl == "error" for lvl, _ in e.logs))

    def test_user_stop_during_wait_ends_engine_without_safety_stop(self) -> None:
        clock = _FakeTime()
        e = _wait_engine(clock, ready_at=float("inf"), stop_at=1000.5)
        with patch.object(engine_mod, "time", clock):
            with self.assertRaises(StopRequested):
                Engine._wait_for_capture_recovery(e, "测试断帧")
        self.assertFalse(e._capture_waiting)
        self.assertFalse(e._safety_stop)
        self.assertEqual(e.last_error, "")
        self.assertEqual(e.notifications, [])
        self.assertEqual(sum(1 for lvl, msg in e.logs if lvl == "warn" and "测试断帧" in msg), 1)
        self.assertFalse(any("采集画面已恢复" in msg for _, msg in e.logs))

    def test_check_waits_for_capture_instead_of_auto_stopping(self) -> None:
        """_check 发现无新帧时进入等待，恢复后返回；不再抛“40 秒无新帧”。"""
        e = Engine.__new__(Engine)
        e._alive = threading.Event()
        e._alive.set()
        e._paused = threading.Event()
        e._capture_waiting = False
        e._track_step = lambda: None
        e.last_error = ""
        state = {"stale": 55.0}
        e.capture = SimpleNamespace(nosignal=False, stale=lambda: state["stale"])
        calls = []

        def recover(reason: str) -> None:
            calls.append(reason)
            state["stale"] = 0.0

        e._wait_for_capture_recovery = recover
        Engine._check(e)
        self.assertEqual(len(calls), 1)
        self.assertIn("没有新帧", calls[0])
        self.assertEqual(e.last_error, "")

    def test_settle_waits_past_40s_then_recognizes_without_safety_stop(self) -> None:
        clock = _FakeTime()
        e = _settle_engine(clock, ready_at=1060.0, recognizes=True)
        with patch.object(engine_mod, "time", clock):
            with patch.object(engine_mod.settings_mod, "load",
                              return_value={"flow": {"shiny_check": True}}):
                with self.assertRaises(_ReachedSettlement):
                    Engine._stage_settle(e, {"settle": {"take": "shiny"}})
        self.assertAlmostEqual(clock.now, 1060.0)
        self.assertFalse(e._safety_stop)
        self.assertFalse(e._capture_waiting)
        self.assertEqual(e.last_error, "")
        self.assertEqual(e.notifications, [])
        self.assertEqual(e.state, "", "等待前没有阶段标题，恢复后应还原而不是串到结算页")
        self.assertEqual(sum(1 for lvl, msg in e.logs
                             if lvl == "warn" and "结算阶段没有新鲜画面" in msg), 1)
        self.assertEqual(sum(1 for lvl, msg in e.logs
                             if lvl == "info" and "采集画面已恢复" in msg), 1)
        self.assertFalse(any(lvl == "error" for lvl, _ in e.logs))

    def test_settle_never_recovers_stays_running_until_user_stops(self) -> None:
        """超过旧版 90 秒也不自动停，不标记“检查未完成”；只看用户是否停止。"""
        clock = _FakeTime()
        e = _settle_engine(clock, ready_at=float("inf"))
        e._alive = threading.Event()
        e._alive.set()
        clock.on_sleep = lambda c: (e._alive.clear() if c.now >= 1100.0 else None)
        with patch.object(engine_mod, "time", clock):
            with patch.object(engine_mod.settings_mod, "load",
                              return_value={"flow": {"shiny_check": True}}):
                with self.assertRaises(StopRequested):
                    Engine._stage_settle(e, {"settle": {"take": "shiny"}})
        self.assertGreaterEqual(clock.now, 1100.0)
        self.assertFalse(e._safety_stop)
        self.assertFalse(e._capture_waiting)
        self.assertEqual(e.notifications, [])
        self.assertNotIn("没有恢复", e.last_error)
        self.assertNotIn("没能确认", e.last_error)
        self.assertFalse(any("采集画面" in msg and "没有恢复" in msg for _, msg in e.logs))

    def test_recovered_frames_confirm_boss_not_shiny_then_leave_and_continue(self) -> None:
        clock = _FakeTime()
        e = _settle_engine(clock, ready_at=1060.0)
        recognized_at = []
        settled_at = []

        def hit(keys):
            recognized_at.append(clock.now)
            return "捉到", 99.0

        e._hit = hit
        e._trip_catches = [{"boss": True}]
        e._dry_run = False

        def settle_with_shiny(take):
            settled_at.append(clock.now)
            return "leave"

        e._settle_with_shiny = settle_with_shiny
        e._leave_settle = lambda boss_only=False: True
        e._timing_commit = lambda profile: None
        e._stage_restart = lambda timeout: True
        e.say = lambda text: None
        with patch.object(engine_mod, "time", clock):
            with patch.object(engine_mod.settings_mod, "load",
                              return_value={"flow": {"shiny_check": True}}):
                result = Engine._stage_settle(e, {"settle": {"take": "shiny"}})
        self.assertTrue(result)
        self.assertFalse(e._safety_stop)
        self.assertFalse(e._boss_shiny_hit)
        self.assertFalse(e._capture_waiting)
        self.assertEqual(e.state, "最终段·结算")
        self.assertGreater(clock.now, 1060.0)
        # 识别到列表后固定等满 1 秒，才进入开菜单验闪。
        self.assertGreaterEqual(settled_at[0] - recognized_at[0], 1.0)

    def test_fresh_frames_that_really_show_unknown_page_still_safety_stop(self) -> None:
        clock = _FakeTime()
        e = _settle_engine(clock, ready_at=-float("inf"), recognizes=False)
        with patch.object(engine_mod, "time", clock):
            with patch.object(engine_mod.settings_mod, "load",
                              return_value={"flow": {"shiny_check": True}}):
                with self.assertRaises(StopRequested):
                    Engine._stage_settle(e, {"settle": {"take": "shiny"}})
        self.assertTrue(e._safety_stop)
        self.assertIn("没认出结算页", e.last_error)
        self.assertFalse(any("采集画面已恢复" in msg for _, msg in e.logs))


if __name__ == "__main__":
    unittest.main()
